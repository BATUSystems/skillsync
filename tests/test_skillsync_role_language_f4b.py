"""Language of the roles, Codex roles and skills in a git repository (CORE-2400-LANG, F4b; spec Z4, Q3 A, L2 A, O3 A, K9d, K18, K22, W11).

F4a decided the language of the text files; F4b gives the same decision to the artefacts that copy or link a layer file: the roles
`.claude/agents/<role>.md`, the Codex roles `.codex/agents/*.toml` and the skills of three hosts (`.github`, `.claude`, `.agents`).
A tracked artefact takes its set of layers from the manifest key `language`, never from the machine (K9d); the machine decides only for an ignored one.
Real `git` on temporary repositories and real `skillsync link` / `instructions` / `doctor` runs; every negative assertion has a positive control,
and the K9d test is proved by a mutation in a copy of the generator outside the tree.
"""
import hashlib
import json
import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_skillsync_attached_translation as attached  # noqa: E402
import test_skillsync_file_language_f4a as f4a  # noqa: E402
from layers_helpers import SKILLSYNC, git, commit, composed_root, generator_version, link_mode, make_layer, needs_os_symlinks, require_os_symlinks, write  # noqa: E402
from skillsync_workflow import boundary, cli, filestate, layers, rolestate  # noqa: E402
from tmp_paths import child, descend  # noqa: E402

ROLE, SKILL, TOML = '.claude/agents/explore.md', '.claude/skills/feature', '.codex/agents/explorer.toml'
GITHUB_SKILL, AGENTS_SKILL = '.github/skills/feature', '.agents/skills/feature'
ARTEFACTS = (ROLE, SKILL, GITHUB_SKILL, AGENTS_SKILL, TOML)
ROLE_TEXT = '---\nname: explore\ndescription: {tag}\n---\nBODY-{tag}\n'
HANDWRITTEN = '---\nname: explore\ndescription: HAND\n---\nBODY-HAND\n'
HANDWRITTEN_HASH = hashlib.sha256(HANDWRITTEN.encode()).hexdigest()   # a state that records exactly this content


def at(root, rel):
    """Path below a project; unlike `descend` it may be (or pass through) a link the generator made."""
    return Path(root) / rel


class RoleCase(f4a.FileLanguageCase):
    """A core checkout whose `core` (Polish) and `core-en` (English) layers differ in the role `explore`, its Codex mapping and the skill `feature`
    (that has a second file only in the core, so its two sets are two different composites)."""

    def checkout(self, *, translation=True, **kwargs):
        base = child(self.work, 'checkout')

        def files(language):
            tag, skill = ('PL', attached.PL_SKILL) if language == 'pl' else ('EN', attached.EN_SKILL)
            return {'instructions/_base.md': f'BASE-{tag}\n', 'instructions/proj.md': f'PROJ-{tag}\n', 'instructions/cb.md': f'CB-{tag}\n',
                    'instructions/cp.md': f'CP-{tag}\n', 'skills/feature/SKILL.md': skill, 'agents/explore.md': ROLE_TEXT.format(tag=tag)}

        core = files('pl')
        core['codex.yaml'] = 'max_concurrent_threads_per_session: 3\nagents:\n  explore:\n    name: explorer\n'
        core['skills/feature/extra.md'] = 'extra\n'
        make_layer(child(base, 'library'), 'core', 'core', core, version=generator_version())
        if translation:
            make_layer(descend(base, 'layers/core-en'), 'core-en', 'org', files('en'), extra_meta=dict(attached.EN_META))
        self.base = base
        return base

    def manifest(self, **extra):
        data = super().manifest(agents=['explore'], skills=['feature'])
        data.update(extra)
        return data

    def seen(self, repo, rel=None):
        """Content of the artefacts: the text of a file, the real target of a link (the composite of a skill), None when absent."""
        out = {}
        for item in (rel,) if rel else ARTEFACTS:
            path = Path(repo) / item
            if path.is_symlink() or path.is_dir():
                out[item] = os.path.realpath(path)
            elif path.is_file():
                out[item] = path.read_text(encoding='utf-8')
            else:
                out[item] = None
        return out

    def words(self, repo, rel):
        """What the artefact says: its file (a skill: `SKILL.md`), read through a link."""
        path = at(repo, rel)
        if path.is_dir():
            path = path / 'SKILL.md'
        return path.read_text(encoding='utf-8')

    def assert_artefact_language(self, repo, language, rels=ARTEFACTS):
        tag, other = ('PL', 'EN') if language == 'pl' else ('EN', 'PL')
        for rel in rels:
            text = self.words(repo, rel)
            if rel == TOML:
                text = tomllib.loads(text)['developer_instructions']
            if rel in (ROLE, TOML):
                self.assertIn(f'BODY-{tag}', text, f'{rel}: {text!r}')
                self.assertNotIn(f'BODY-{other}', text, f'{rel}: {text!r}')
            else:
                self.assertIn('Funkcja' if language == 'pl' else '# Feature', text, f'{rel}: {text!r}')
                self.assertNotIn('# Feature' if language == 'pl' else 'Funkcja', text, f'{rel}: {text!r}')

    def context(self, repo):
        """(manifest, config of the project) as `link` builds them."""
        manifest = cli.load_yaml(at(repo, '.github/.skillsync.yaml'))
        return manifest, cli.with_layers(cli.load_config(), layers.resolve_layers(repo))

    def status(self, repo, rels=ARTEFACTS):
        return git(repo, 'status', '--porcelain', '--', *rels).stdout

    def doctor(self, repo, *extra):
        process = subprocess.run([sys.executable, str(SKILLSYNC), 'doctor', str(repo), *extra], capture_output=True, text=True,
                                 env=dict(os.environ), timeout=300)
        return process

    def doctor_findings(self, repo):
        process = self.doctor(repo, '--json')
        self.assertNotIn('Traceback', process.stderr)
        data = json.loads(process.stdout)
        return process, [item for item in data.get('findings', data if isinstance(data, list) else []) if isinstance(item, dict)]

    def seeded_roles(self, name, machine, *, tracked=ARTEFACTS, **manifest):
        """Artefacts generated by a machine speaking `machine` (all ignored), then tracked (what a team that committed them did)."""
        self.configure(language=machine)
        repo = self.repo(name, **manifest)
        self.run_command(repo)
        self.assert_artefact_language(repo, machine)
        self.track(repo, tracked)
        return repo


class TrackedArtefactsFollowTheKeyTest(RoleCase):
    """K9d: a tracked role, skill or Codex role has the set of the manifest key; the machine does not change it (`git status` clean)."""

    def test_key_pl_machines_en_none_pl_change_nothing(self):
        self.checkout()
        repo = self.seeded_roles('k9d-pl', 'pl', language='pl')
        before = self.seen(repo)
        self.assertTrue(all(value is not None for value in before.values()), before)   # control: every artefact exists
        for machine in ('en', None, 'pl'):
            for command in ('link', 'instructions'):
                with self.subTest(machine=machine, command=command):
                    self.configure(language=machine)
                    out = self.run_command(repo, command)
                    self.assertEqual(self.status(repo), '', out)
                    self.assertEqual(git(repo, 'diff', '--', *ARTEFACTS).stdout, '')
                    self.assertEqual(self.seen(repo), before)
                    self.assert_artefact_language(repo, 'pl')

    def test_key_pl_with_the_copy_method_changes_nothing_either(self):
        self.checkout()
        repo = self.seeded_roles('k9d-copy', 'pl', language='pl', sync={'method': 'copy'})
        self.assertFalse(at(repo, ROLE).is_symlink())   # control: a real file with copy
        before = self.seen(repo)
        self.configure(language='en')
        out = self.run_command(repo)
        self.assertEqual(self.status(repo), '', out)
        self.assertEqual(self.seen(repo), before)
        self.assert_artefact_language(repo, 'pl')

    @needs_os_symlinks
    @link_mode('symlink')  # composites exist only with links: pinned, also for the child processes
    def test_key_en_machine_pl_gives_roles_skills_and_codex_roles_in_english(self):
        """The artefacts were committed in Polish (no key); the key `en` is added: one run gives all of them in English whatever the machine says,
        with the composite of the derived set under `.en` and its entry `<project>#core,core-en` in `.projects.lang.json`."""
        self.checkout()
        repo = self.seeded_roles('k9d-en', 'pl')
        self.set_manifest(repo, language='en')
        self.configure(language='pl')
        out = self.run_command(repo)
        self.assert_artefact_language(repo, 'en')
        self.assertNotEqual(self.status(repo, (ROLE, TOML)), '', out)   # control: the key really changed the tracked files
        registry = json.loads((composed_root() / '.projects.lang.json').read_text(encoding='utf-8'))
        self.assertEqual(list(registry), [f'{at(repo, "").resolve()}#core,core-en'])
        self.assertEqual(list(registry.values()), [{'feature': Path(os.path.realpath(at(repo, SKILL))).name}])
        self.assertTrue(Path(os.path.realpath(at(repo, SKILL))).parent.parent.name == '.en')
        after = self.seen(repo)
        self.run_command(repo)   # the second run changes nothing
        self.assertEqual(self.seen(repo), after)
        self.configure(language='en')
        self.run_command(repo)
        self.assertEqual(self.seen(repo), after)

    def test_no_key_keeps_the_set_of_the_rule_for_tracked_artefacts(self):
        """L2 A: a manifest without the key: the machine `en` does not translate what is tracked; ignored artefacts follow the machine."""
        self.checkout()
        repo = self.seeded_roles('l2', 'pl')   # no key
        before = self.seen(repo)
        for machine in ('en', None):
            with self.subTest(machine=machine):
                self.configure(language=machine)
                self.run_command(repo)
                self.assertEqual(self.status(repo), '')
                self.assertEqual(self.seen(repo), before)
                self.assert_artefact_language(repo, 'pl')

    def test_ignored_artefacts_follow_the_machine(self):
        """Positive control of the tests above: with nothing tracked the same projects follow the machine, so equal results are no accident."""
        self.checkout()
        for machine, key in (('en', 'pl'), ('pl', 'en')):
            with self.subTest(machine=machine, key=key):
                self.configure(language=machine)
                repo = self.repo(f'ignored-{machine}', language=key)
                self.run_command(repo)
                self.assert_artefact_language(repo, machine)
                self.assertEqual(git(repo, 'ls-files', '--', *ARTEFACTS).stdout, '')
                for rel in (ROLE, TOML):
                    self.assertEqual(git(repo, 'check-ignore', '-q', '--', rel, check=False).returncode, 0, rel)

    def test_each_artefact_has_its_own_language_by_its_own_state(self):
        self.checkout()
        repo = self.seeded_roles('mixed', 'pl', tracked=(ROLE, SKILL), language='pl')
        self.configure(language='en')
        self.run_command(repo)
        self.assert_artefact_language(repo, 'pl', (ROLE, SKILL))   # tracked: the key
        self.assert_artefact_language(repo, 'en', (TOML, GITHUB_SKILL, AGENTS_SKILL))   # ignored: the machine
        self.assertEqual(self.status(repo, (ROLE, SKILL)), '')

    def test_a_tracked_file_below_a_skill_makes_the_skill_tracked(self):
        """Only `SKILL.md` of the copy is tracked (a link to a directory is not): the skill still counts as "to git"."""
        self.checkout()
        repo = self.seeded_roles('below', 'pl', tracked=(ROLE, f'{SKILL}/SKILL.md'), language='pl', sync={'method': 'copy'})
        state = filestate.ProjectFileState(repo)
        state.prepare([SKILL, GITHUB_SKILL])
        self.assertEqual(state.state(SKILL), filestate.TRACKED)
        self.assertEqual(state.state(GITHUB_SKILL), filestate.IGNORED)   # control: a sibling with nothing tracked below
        self.configure(language='en')
        self.run_command(repo)
        self.assert_artefact_language(repo, 'pl', (ROLE, SKILL))
        self.assert_artefact_language(repo, 'en', (GITHUB_SKILL,))


class InstructionsWithCodexRolesTest(RoleCase):
    """`instructions` also runs `build_codex`: skills and roles of Codex follow the same decision."""

    def test_tracked_codex_role_and_skill_stay_with_instructions(self):
        self.checkout()
        repo = self.seeded_roles('instr', 'pl', tracked=(TOML, AGENTS_SKILL), language='pl')
        before = self.seen(repo)
        for machine in ('en', None):
            self.configure(language=machine)
            out = self.run_command(repo, 'instructions')
            self.assertEqual(self.status(repo, (TOML, AGENTS_SKILL)), '', out)
            self.assertEqual(self.seen(repo), before)

    def test_instructions_follow_the_machine_for_an_ignored_codex_role(self):
        """Control: the same command rewrites the Codex role that nobody tracks, so the previous equality is not an unchanged generator."""
        self.checkout()
        repo = self.seeded_roles('instr-ign', 'pl', tracked=(AGENTS_SKILL,), language='pl')
        self.configure(language='en')
        self.run_command(repo, 'instructions')
        self.assertEqual(self.status(repo, (AGENTS_SKILL,)), '')
        self.assertIn('BODY-EN', tomllib.loads(at(repo, TOML).read_text(encoding='utf-8'))['developer_instructions'])

    def test_instructions_with_key_en_change_the_tracked_codex_role_in_english(self):
        self.checkout()
        repo = self.seeded_roles('instr-en', 'pl', tracked=(TOML, AGENTS_SKILL))
        self.set_manifest(repo, language='en')
        self.configure(language='pl')
        self.run_command(repo, 'instructions')
        self.assert_artefact_language(repo, 'en', (TOML, AGENTS_SKILL))

    def test_dry_run_writes_nothing(self):
        self.checkout()
        repo = self.seeded_roles('dry', 'pl', language='en')
        before = self.seen(repo)
        mtimes = {rel: at(repo, rel).lstat().st_mtime_ns for rel in ARTEFACTS}
        out = self.run_command(repo, 'link', '--dry-run')
        self.assertEqual(self.seen(repo), before, out)
        self.assertEqual({rel: at(repo, rel).lstat().st_mtime_ns for rel in ARTEFACTS}, mtimes)
        self.run_command(repo)   # control: the real run does change the tracked Polish artefacts to the key `en`
        self.assertNotEqual(self.seen(repo), before)


class RefreshedCopyIsSeenByGitTest(RoleCase):
    """A copy written by `link` gets its own time: new content of the same size, from a source with the time of the old one, shows in `git status`."""

    def files_of(self, repo):
        """{relative path: (bytes, mode, mtime)} of every file of the project outside `.git`."""
        found = {}
        for directory, names, files in os.walk(repo):
            names[:] = [name for name in names if name != '.git']
            for name in files:
                path = Path(directory) / name
                info = path.stat()
                found[path.relative_to(repo).as_posix()] = (path.read_bytes(), info.st_mode, info.st_mtime_ns)
        return found

    def test_copy_file_writes_only_a_real_change(self):
        stamp = 1_000_000_000
        base = child(self.root, 'copy-file')
        base.mkdir()
        source, dest = descend(base, 'source'), descend(base, 'dest')
        source.write_bytes(b'one\n')
        boundary.copy_file(source, dest)
        for executable in (False, True):
            with self.subTest(executable=executable):
                boundary.copy_file(source, dest, executable)
                os.utime(dest, (stamp, stamp))
                mode = dest.stat().st_mode
                boundary.copy_file(source, dest, executable)
                self.assertEqual((dest.stat().st_mtime, dest.stat().st_mode), (stamp, mode))   # same bytes, same mode: nothing written
        source.write_bytes(b'two\n')
        os.utime(source, (stamp, stamp))
        boundary.copy_file(source, dest)
        self.assertEqual(dest.read_bytes(), b'two\n')
        self.assertNotEqual(dest.stat().st_mtime, stamp)   # a real change gets a fresh time, whatever the time of the source

    def test_copy_file_refuses_a_destination_that_is_the_source(self):
        base = child(self.root, 'same-file')
        base.mkdir()
        source, linked = descend(base, 'source'), descend(base, 'linked')
        source.write_bytes(b'one\n')
        os.link(source, linked)   # a hard link needs no right to make symlinks (Windows)
        dests = [source, linked]
        if hasattr(os, 'symlink') and os.name != 'nt':
            os.symlink(source, descend(base, 'symlinked'))
            dests.append(descend(base, 'symlinked'))
        before = (source.stat().st_mode, source.stat().st_mtime_ns)
        for dest in dests:
            with self.subTest(dest=dest.name), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaisesRegex(boundary.BoundaryError, 'same file as the source'):
                    boundary.copy_file(source, dest, executable=True)
            self.assertEqual((source.stat().st_mode, source.stat().st_mtime_ns), before)
            self.assertEqual(source.read_bytes(), b'one\n')

    def test_second_and_third_copy_link_change_nothing(self):
        self.checkout()
        self.configure(language='pl')
        repo = self.repo('idempotent-copy', language='pl', sync={'method': 'copy'})
        self.run_command(repo)
        first = self.files_of(repo)
        self.assertIn(ROLE, first)   # control: the copies are among the files compared
        self.assertIn(f'{SKILL}/SKILL.md', first)
        for _ in range(2):
            self.run_command(repo)
            again = self.files_of(repo)
            self.assertEqual(sorted(again), sorted(first))
            self.assertEqual([rel for rel in first if again[rel] != first[rel]], [])   # bytes, mode and time of every file

    def test_same_size_and_source_time_still_show_as_modified(self):
        stamp = 1_000_000_000
        self.checkout()
        repo = self.seeded_roles('same-size', 'pl', language='pl', sync={'method': 'copy'})
        git(repo, 'config', 'core.trustctime', 'false')   # only size and mtime, what git on Windows can compare
        git(repo, 'config', 'core.checkStat', 'minimal')
        os.utime(at(repo, ROLE), (stamp, stamp))
        git(repo, 'update-index', '--refresh')
        self.assertEqual(self.status(repo, (ROLE,)), '')   # control: the index holds the old time
        sources = [path for path in self.work.rglob('explore.md')
                   if path.parent.name == 'agents' and repo not in path.parents and 'BODY-PL' in path.read_text(encoding='utf-8')]
        self.assertTrue(sources)
        for source in sources:
            source.write_bytes(source.read_bytes().replace(b'BODY-PL', b'BODY-PX'))
            os.utime(source, (stamp, stamp))
        self.run_command(repo)
        self.assertIn('BODY-PX', self.words(repo, ROLE))   # control: `link` did refresh the copy
        self.assertIn(ROLE, self.status(repo, (ROLE,)))


class MutationProvesTheTestOfK9dTest(RoleCase):
    """Positive control: a generator that gives a tracked artefact the set of the MACHINE changes it; the K9d scenario catches it."""

    NEEDLE = f4a.MutationProvesTheTestOfK9.NEEDLE

    def mutant(self):
        target = child(self.root, 'mutant')
        target.mkdir()
        shutil.copytree(Path(layers.__file__).parent, descend(target, 'skillsync_workflow'), ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copy2(SKILLSYNC, descend(target, 'skillsync'))
        source = descend(target, 'skillsync_workflow/cli.py')
        text = source.read_text(encoding='utf-8')
        self.assertEqual(text.count(self.NEEDLE), 1, 'the mutation target moved: update NEEDLE to the line of `file_set` that chooses the set')
        source.write_text(text.replace(self.NEEDLE, 'chosen, _found = project_set, []'), encoding='utf-8')
        return descend(target, 'skillsync')

    def scenario(self, name, script):
        self.checkout()
        repo = self.seeded_roles(name, 'pl', language='pl')
        self.configure(language='en')
        self.run_command(repo, script=script)
        return repo

    def test_the_mutant_changes_every_kind_of_tracked_artefact_and_the_real_generator_none(self):
        real = self.scenario('mut-real', SKILLSYNC)
        self.assertEqual(self.status(real), '')
        self.assert_artefact_language(real, 'pl')
        mutant = self.scenario('mut-mutant', self.mutant())
        changed = {line[3:] for line in self.status(mutant).splitlines()}
        for rel in (ROLE, TOML):
            self.assertIn(rel, changed, f'{rel} should be changed by the mutant: {changed}')
            self.assertIn('BODY-EN', self.words(mutant, rel))
        for rel in (SKILL, GITHUB_SKILL, AGENTS_SKILL):
            self.assertTrue(any(item.startswith(rel) for item in changed), f'{rel} should be changed by the mutant: {changed}')
        self.assert_artefact_language(mutant, 'en')


class CloneWithoutStateTest(RoleCase):
    """W11: a fresh clone has the tracked roles and no `.github/.skillsync-state.json`; `link` must not take over or rewrite a role it did not place."""

    def clone(self, repo, name, *, symlinks):
        """A clone with `core.symlinks` set explicitly (and kept in the clone), so the machine setting does not decide how a tracked link
        is checked out (Git for Windows ships with it off)."""
        target = child(self.root, name)
        git(self.root, 'clone', '-q', '-c', f'core.symlinks={str(symlinks).lower()}', str(repo), str(target))
        git(target, 'config', 'user.email', 'dev@example.test')
        git(target, 'config', 'user.name', 'Dev')
        return target

    def test_link_on_a_clone_does_not_rewrite_a_role_without_a_state_entry(self):
        for method in ('copy', 'symlink'):
            with self.subTest(method=method):
                self.checkout()
                repo = self.seeded_roles(f'w11-{method}', 'pl', language='pl', sync={'method': method})
                git(repo, 'add', '-f', '.github/.skillsync.yaml')
                commit(repo, 'manifest')
                clone = self.clone(repo, f'clone-{method}', symlinks=True)
                self.assertFalse(at(clone, '.github/.skillsync-state.json').exists())   # control: no state in a clone
                before = {rel: self.seen(clone, rel) for rel in (ROLE, TOML)}
                self.configure(language='en')
                out = self.run_command(clone)
                self.assertEqual(self.status(clone, (ROLE, TOML)), '', out)
                self.assertEqual({rel: self.seen(clone, rel) for rel in (ROLE, TOML)}, before)
                self.assertEqual(self.words(clone, ROLE).count('BODY-PL'), 1)

    @needs_os_symlinks
    @link_mode('symlink')  # the tracked role has to be a link in the index
    def test_link_on_a_clone_restores_a_tracked_role_link_that_git_checked_out_as_a_file(self):
        self.checkout()
        repo = self.seeded_roles('w11-placeholder', 'pl', language='pl', sync={'method': 'symlink'})
        git(repo, 'add', '-f', '.github/.skillsync.yaml')
        commit(repo, 'manifest')
        clone = self.clone(repo, 'clone-placeholder', symlinks=False)
        role = at(clone, ROLE)
        self.assertTrue(git(clone, 'ls-files', '-s', '--', ROLE).stdout.startswith('120000 '))   # control: tracked as a link
        self.assertFalse(role.is_symlink())                                                      # control: checked out as a file
        target = role.read_text(encoding='utf-8')
        toml = self.seen(clone, TOML)
        self.configure(language='en')
        out = self.run_command(clone)
        self.assertTrue(role.is_symlink(), out)
        self.assertEqual(os.path.normcase(os.path.realpath(role)), os.path.normcase(os.path.realpath(target)), out)
        self.assertEqual(self.status(clone, (ROLE, TOML)), '', out)
        self.assertEqual(self.seen(clone, TOML), toml)
        self.assertEqual(self.words(clone, ROLE).count('BODY-PL'), 1)

    def test_a_hand_written_tracked_role_survives_link_in_every_language_setup(self):
        for machine, key in (('en', 'pl'), ('en', None), ('pl', None), ('pl', 'en')):
            with self.subTest(machine=machine, key=key):
                self.checkout()
                self.configure(language=machine)
                repo = self.repo(f'hand-{machine}-{key}', language=key)
                write(at(repo, ROLE), HANDWRITTEN)
                git(repo, 'add', '-f', ROLE)
                commit(repo, 'role')
                self.run_command(repo)
                self.assertEqual(at(repo, ROLE).read_text(encoding='utf-8'), HANDWRITTEN)
                self.assertEqual(self.status(repo, (ROLE,)), '')
                self.assertFalse(at(repo, ROLE).is_symlink())


class RoleLanguageWarningTest(RoleCase):
    """K18: `doctor` warns about a tracked ordinary role `link` did not create when the skills of the project are not Polish (Q3 A addendum for the key `pl`)."""

    def hand_role(self, name, machine, key, *, track=True, state=None, symlink=False):
        self.configure(language=machine)
        repo = self.repo(name, language=key)
        path = at(repo, ROLE)
        if symlink:
            require_os_symlinks(self)
            write(at(repo, 'elsewhere/explore.md'), HANDWRITTEN)
            path.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(os.path.relpath(at(repo, 'elsewhere/explore.md'), path.parent), path)
        else:
            write(path, HANDWRITTEN)
        if track:
            git(repo, 'add', '-f', '--', ROLE)
            commit(repo, 'role')
        if state is not None:
            write(at(repo, '.github/.skillsync-state.json'), json.dumps(state))
        return repo

    def warnings(self, repo):
        process = self.doctor(repo)
        self.assertNotIn('Traceback', process.stderr)
        text = process.stdout + process.stderr
        return text, [line for line in text.splitlines() if ROLE in line and 'did not create' in line]

    def test_a_tracked_foreign_role_warns_with_the_path_when_skills_are_english(self):
        self.checkout()
        for machine, key in (('en', 'pl'), ('en', None), ('en', 'en')):
            with self.subTest(machine=machine, key=key):
                repo = self.hand_role(f'k18-{machine}-{key}', machine, key)
                before = (at(repo, ROLE).read_bytes(), at(repo, ROLE).stat().st_mtime_ns)
                text, lines = self.warnings(repo)
                self.assertEqual(len(lines), 1, text)
                self.assertIn("'en'", lines[0])
                self.assertEqual((at(repo, ROLE).read_bytes(), at(repo, ROLE).stat().st_mtime_ns), before)   # doctor leaves the file alone
                self.assertEqual(self.status(repo, (ROLE,)), '')

    def test_the_manifest_key_pl_adds_the_addendum_of_q3_a_and_only_it(self):
        self.checkout()
        with_key = self.warnings(self.hand_role('k18-q3', 'en', 'pl'))[1]
        without = self.warnings(self.hand_role('k18-noq3', 'en', None))[1]
        self.assertEqual((len(with_key), len(without)), (1, 1))
        self.assertIn("manifest language is 'pl'", with_key[0])
        self.assertNotIn("manifest language is 'pl'", without[0])   # control: the addendum is not there without the key

    def test_no_warning_when_skills_are_polish_or_the_role_is_not_foreign(self):
        self.checkout()
        cases = {
            'polish-skills': dict(machine='pl', key=None),
            'untracked': dict(machine='en', key='pl', track=False),
            'symlink': dict(machine='en', key='pl', symlink=True),
            'in-state': dict(machine='en', key='pl', state={'claude-agent:explore.md': HANDWRITTEN_HASH}),
        }
        for name, options in cases.items():
            with self.subTest(case=name):
                repo = self.hand_role(f'k18-no-{name}', options.pop('machine'), options.pop('key'), **options)
                text, lines = self.warnings(repo)
                self.assertEqual(lines, [], text)
        # control: the very same project becomes a warning when the one thing is changed back (tracked, ordinary file, no state, English skills)
        self.assertEqual(len(self.warnings(self.hand_role('k18-control', 'en', 'pl'))[1]), 1)

    def test_the_gate_counts_the_set_of_the_manifest_key_en_on_a_polish_machine(self):
        self.checkout()
        lines = self.warnings(self.hand_role('k18-pl-en', 'pl', 'en'))[1]
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("'en'", lines[0])
        self.assertIn('run', lines[0])
        self.assertIn('a clone has no state', lines[0])
        self.assertEqual(self.warnings(self.hand_role('k18-pl-pl', 'pl', 'pl'))[1], [])   # control: the key `pl` on a Polish machine

    def test_the_role_placed_by_link_has_a_state_entry_and_does_not_warn_but_a_clone_does(self):
        self.checkout()
        repo = self.seeded_roles('k18-w11', 'en', language='pl', sync={'method': 'copy'})
        git(repo, 'add', '-f', '.github/.skillsync.yaml')
        commit(repo, 'manifest')
        self.assertEqual(self.warnings(repo)[1], [])   # `link` created it (it is in the state)
        clone = child(self.root, 'k18-clone')
        git(self.root, 'clone', '-q', str(repo), str(clone))
        self.assertFalse(at(clone, '.github/.skillsync-state.json').exists())
        text, lines = self.warnings(clone)
        self.assertEqual(len(lines), 1, text)   # W11: no state in a clone, the role looks foreign

    def test_foreign_tracked_roles_unit(self):
        self.checkout()
        repo = self.hand_role('k18-unit', 'en', 'pl')
        self.assertEqual(rolestate.foreign_tracked_roles(repo, ['explore']), [ROLE])
        self.assertEqual(rolestate.foreign_tracked_roles(repo, ['absent']), [])   # no such role
        outside = child(self.root, 'not-git')
        write(at(outside, ROLE), HANDWRITTEN)
        self.assertEqual(rolestate.foreign_tracked_roles(outside, ['explore']), [])   # outside git nothing is tracked

    def test_a_state_entry_counts_only_while_the_file_has_the_recorded_content(self):
        """The unit of the next test: legacy and per-file entries; a stale hash, `base: null` and a broken entry prove nothing."""
        self.checkout()
        repo = self.hand_role('k18-hash', 'en', 'pl')
        key = 'claude-agent:explore.md'
        for state, foreign in (({key: HANDWRITTEN_HASH}, []), ({'files': {key: {'owner': 'core', 'base': HANDWRITTEN_HASH}}}, []),
                               ({key: 'a' * 64}, [ROLE]), ({'files': {key: {'owner': 'core', 'base': 'a' * 64}}}, [ROLE]),
                               ({'files': {key: {'owner': 'core', 'base': None}}}, [ROLE]), ({'files': {key: 'x'}}, [ROLE]),
                               ({'claude-agent:other.md': HANDWRITTEN_HASH}, [ROLE]), ({}, [ROLE])):
            with self.subTest(state=state):
                write(at(repo, '.github/.skillsync-state.json'), json.dumps(state))
                self.assertEqual(rolestate.foreign_tracked_roles(repo, ['explore']), foreign)
        write(at(repo, '.github/.skillsync-state.json'), json.dumps({key: HANDWRITTEN_HASH}))
        at(repo, ROLE).write_bytes(HANDWRITTEN.replace('\n', '\r\n').encode())   # autocrlf is not an edit
        self.assertEqual(rolestate.foreign_tracked_roles(repo, ['explore']), [])
        self.assertEqual(rolestate._content_hash(at(repo, ROLE)), cli.tree_hash(at(repo, ROLE)))

    def test_a_hand_written_role_that_replaced_a_copy_is_not_advised_to_be_untracked(self):
        """Copy mode (manifest `sync.method`, so it holds in every run): the entry of the replaced copy stays in the state."""
        self.checkout()
        self.configure(language='en')
        repo = self.repo('k18-replaced', language='pl', sync={'method': 'copy'})
        self.run_command(repo)
        state = json.loads(at(repo, '.github/.skillsync-state.json').read_text(encoding='utf-8'))
        self.assertIn('claude-agent:explore.md', state['files'])   # control: `link` recorded the copy
        git(repo, 'add', '-f', '--', ROLE)
        commit(repo, 'copy')
        self.assertEqual(rolestate.foreign_tracked_roles(repo, ['explore']), [])   # control: the untouched copy is ours
        write(at(repo, ROLE), HANDWRITTEN)
        git(repo, 'add', '-f', '--', ROLE)
        commit(repo, 'hand')
        commands, reason = self.untrack(repo)
        self.assertEqual(commands, [], reason)
        self.assertIn('Not listed for untracking', reason)
        self.assertEqual(len(self.warnings(repo)[1]), 1)

    def ignored_and_tracked_role(self, name, machine, key, *, also=()):
        """The team's own role under a name `link` writes an ignore entry for, tracked; `also` = generated files tracked next to it."""
        self.configure(language=machine)
        repo = self.repo(name, language=key)
        self.run_command(repo)   # writes the `.gitignore` entries of `.claude`
        at(repo, ROLE).unlink(missing_ok=True)
        write(at(repo, ROLE), HANDWRITTEN)
        git(repo, 'add', '-f', '--', ROLE, *also)
        commit(repo, 'role')
        return repo

    def untrack(self, repo):
        """(the lines with the `git rm --cached` command, the whole text) of the `.gitignore` warning of `doctor`."""
        reasons = [item.get('reason', '') for item in self.doctor_findings(repo)[1] if 'are tracked in git' in item.get('reason', '')]
        self.assertEqual(len(reasons), 1, reasons)
        return [line for line in reasons[0].split('\n') if 'rm --cached' in line], reasons[0]

    def test_the_foreign_role_is_never_advised_to_be_untracked(self):
        """`untrack_message` and K18 do not contradict each other: no `git rm --cached` of a role `link` does not own, English or Polish skills."""
        self.checkout()
        for machine, key, k18 in (('en', 'pl', 1), ('pl', 'pl', 0), ('en', None, 1), ('pl', None, 0)):
            with self.subTest(machine=machine, key=key):
                repo = self.ignored_and_tracked_role(f'k18-both-{machine}-{key}', machine, key)
                text, lines = self.warnings(repo)
                self.assertEqual(len(lines), k18, text)
                commands, reason = self.untrack(repo)
                self.assertEqual(commands, [], reason)   # the role is the only tracked ignored file: no command at all
                self.assertIn('Not listed for untracking', reason)
                self.assertIn(ROLE, reason)

    def test_other_tracked_generated_files_keep_the_untrack_command_without_the_foreign_role(self):
        """Control: the command is still there for the rest, and names the role only when `link` created it."""
        self.checkout()
        repo = self.ignored_and_tracked_role('k18-rest', 'pl', 'pl', also=(TOML,))
        advice, reason = self.untrack(repo)
        self.assertEqual(len(advice), 1, reason)
        self.assertIn(TOML, advice[0])
        self.assertNotIn(ROLE, advice[0])
        write(at(repo, '.github/.skillsync-state.json'), json.dumps({'claude-agent:explore.md': HANDWRITTEN_HASH}))
        advice, reason = self.untrack(repo)
        self.assertIn(ROLE, advice[0], reason)
        self.assertNotIn('Not listed for untracking', reason)


class BrokenCodexYamlTest(RoleCase):
    def test_a_broken_codex_yaml_does_not_stop_the_read_of_the_git_state(self):
        base = self.checkout()
        self.configure(language='pl')
        repo = self.repo('broken-codex', language='en')
        manifest, config = self.context(repo)
        del manifest['agents']   # the roster then comes from `codex.yaml`
        self.assertIn(ROLE, cli.generated_file_rels(repo, manifest, config, 'link'))   # control: the readable file gives the roles
        write(descend(base, 'library/codex.yaml'), 'agents: [broken\n')
        manifest, config = self.context(repo)
        del manifest['agents']
        with self.assertRaises(ValueError):
            cli.resolve_roles(manifest, config)   # control: the file really is unreadable
        rels = cli.generated_file_rels(repo, manifest, config, 'link')
        self.assertIn(SKILL, rels)
        self.assertNotIn(ROLE, rels)
        cli.prepare_file_state(repo, manifest, config, 'link')
        self.assertIsNotNone(config.get(cli.FILESTATE_KEY))   # the state of the other files was asked


@needs_os_symlinks
class UsesComposedCacheTest(RoleCase):
    """`uses_composed_cache` counts the set of a file "to git": the lock is taken before the first write when only that set needs a composite."""

    @link_mode('symlink')  # composites exist only with links: pinned, also for the child processes
    def test_a_skill_with_two_owners_only_in_the_set_of_the_key_needs_the_cache(self):
        """The machine set is `core` only (machine pl), the set of the key `en` is `core` + `core-en`: the skill has two owners only there."""
        self.checkout()
        self.configure(language='pl')
        repo_en = self.repo('cache-en', language='en', skills=['feature'])
        repo_pl = self.repo('cache-pl', language='pl', skills=['feature'])
        for repo, expected in ((repo_en, True), (repo_pl, False)):
            with self.subTest(project=repo.name):
                manifest, config = self.context(repo)
                self.assertEqual(cli.uses_composed_cache(repo, manifest, config, ['feature']), expected)

    def test_the_lock_message_is_not_needed_for_a_machine_without_core_en(self):
        """Control: without the translation layer on the machine and with the key `pl` no composite is needed (the core has one owner of `feature`)."""
        self.checkout(translation=False)
        self.configure(language='pl')
        repo = self.repo('cache-none', language='pl', skills=['feature'])
        manifest, config = self.context(repo)
        self.assertFalse(cli.uses_composed_cache(repo, manifest, config, ['feature']))


class FileStateChunksTest(RoleCase):
    """`filestate`: one `ls-files` call up to 400 paths, chunks above it, a directory is tracked when a file below it is."""

    def trace(self, repo, rels):
        trace = child(self.root, 'trace.log')
        trace.unlink(missing_ok=True)
        old = os.environ.get('GIT_TRACE')
        os.environ['GIT_TRACE'] = str(trace)
        try:
            state = filestate.ProjectFileState(repo)
            state.prepare(rels)
        finally:
            if old is None:
                del os.environ['GIT_TRACE']
            else:
                os.environ['GIT_TRACE'] = old
        lines = trace.read_text(encoding='utf-8', errors='replace').splitlines() if trace.exists() else []
        calls = [line for line in lines if re.search(r'\bls-files\b', line) and ':(literal)' in line]
        return state, calls

    def test_400_paths_are_one_call_and_401_are_two(self):
        repo = self.make_repo('chunks')
        write(at(repo, 'a.txt'), 'a\n')
        git(repo, 'add', 'a.txt')
        commit(repo, 'a')
        self.assertEqual(filestate.PATHSPEC_CHUNK, 400)
        rels = ['a.txt'] + [f'missing/{index}.txt' for index in range(399)]
        state, calls = self.trace(repo, rels)
        self.assertEqual(len(calls), 1, len(calls))
        self.assertEqual(state.state('a.txt'), filestate.TRACKED)
        state, calls = self.trace(repo, rels + ['missing/last.txt'])
        self.assertEqual(len(calls), 2, len(calls))
        self.assertEqual(state.state('a.txt'), filestate.TRACKED)
        self.assertEqual(state.state('missing/last.txt'), filestate.UNTRACKED)

    def test_a_tracked_path_in_a_later_chunk_is_found(self):
        repo = self.make_repo('chunks-late')
        write(at(repo, 'late.txt'), 'x\n')
        git(repo, 'add', 'late.txt')
        commit(repo, 'late')
        rels = [f'missing/{index}.txt' for index in range(850)] + ['late.txt']
        state, calls = self.trace(repo, rels)
        self.assertEqual(len(calls), 3, len(calls))
        self.assertEqual(state.state('late.txt'), filestate.TRACKED)
        self.assertEqual(state.state('missing/0.txt'), filestate.UNTRACKED)

    def test_a_directory_is_tracked_when_a_file_below_it_is_and_not_otherwise(self):
        repo = self.make_repo('dirs')
        write(at(repo, 'skills/one/SKILL.md'), 'x\n')
        write(at(repo, 'skills/one/deep/more.md'), 'x\n')
        write(at(repo, 'skills/two/SKILL.md'), 'x\n')
        git(repo, 'add', 'skills/one')
        commit(repo, 'one')
        state = filestate.ProjectFileState(repo)
        state.prepare(['skills/one', 'skills/one/deep', 'skills/two', 'skills'])
        self.assertEqual(state.state('skills/one'), filestate.TRACKED)
        self.assertEqual(state.state('skills/one/deep'), filestate.TRACKED)
        self.assertEqual(state.state('skills'), filestate.TRACKED)
        self.assertEqual(state.state('skills/two'), filestate.UNTRACKED)   # control: nothing tracked below it

    def test_a_failing_chunk_makes_the_whole_batch_unknown(self):
        repo = self.make_repo('chunks-fail')
        write(at(repo, 'a.txt'), 'a\n')
        git(repo, 'add', 'a.txt')
        commit(repo, 'a')
        calls = []

        def run(project_dir, args, data=None, timeout=filestate.GIT_TIMEOUT):
            calls.append(args)
            if len(calls) == 2:
                return 1, b'', 'fatal: something else'
            return filestate.run_git(project_dir, args, data, timeout)

        state = filestate.ProjectFileState(repo)
        state._run = run
        state.prepare(['a.txt'] + [f'm/{index}.txt' for index in range(500)])
        self.assertEqual(state.state('a.txt'), filestate.UNKNOWN)   # not a half answer from the first chunk
        self.assertEqual(state.state('m/499.txt'), filestate.UNKNOWN)


class GitCallsWithRolesTest(RoleCase):
    """W9 with roles: roles, Codex roles and skills of three hosts join the same single `ls-files`."""

    def git_calls(self, repo, command='link'):
        trace = child(self.root, f'trace-{repo.name}-{command}.log')
        self.run_command(repo, command, env={'GIT_TRACE': str(trace)})
        lines = trace.read_text(encoding='utf-8', errors='replace').splitlines()
        listing = [line for line in lines if re.search(r'\bls-files\b', line) and ':(literal)' in line]
        ignoring = [line for line in lines if re.search(r'\bcheck-ignore\b', line) and '--stdin' in line]
        self.assertTrue([line for line in lines if re.search(r'\bgit\b', line)])
        return listing, ignoring

    def test_link_asks_ls_files_once_for_text_files_roles_and_skills(self):
        self.checkout()
        self.configure(language='en')
        listing, _ignoring = self.git_calls(self.repo('calls-link', language='pl'))
        self.assertEqual(len(listing), 1, listing)
        for rel in (ROLE, SKILL, GITHUB_SKILL, AGENTS_SKILL, TOML, f4a.COPILOT):
            self.assertIn(f':(literal){rel}', listing[0], rel)

    def test_instructions_ask_once_and_include_only_the_codex_artefacts(self):
        self.checkout()
        self.configure(language='en')
        listing, ignoring = self.git_calls(self.repo('calls-instr', language='pl'), 'instructions')
        self.assertEqual(len(listing), 1, listing)
        self.assertEqual(len(ignoring), 1, ignoring)
        for rel in (AGENTS_SKILL, TOML):
            self.assertIn(f':(literal){rel}', listing[0], rel)
        for rel in (ROLE, SKILL, GITHUB_SKILL):
            self.assertNotIn(f':(literal){rel}', listing[0], rel)   # `instructions` writes neither Claude nor `.github` artefacts

    def test_generated_file_rels_lists_the_three_hosts_roles_and_codex_roles(self):
        self.checkout()
        self.configure(language='pl')
        repo = self.repo('rels', language='pl', cursor={'rules': {'base': 'cb', 'project': 'cp'}, 'skills': True})
        manifest, config = self.context(repo)
        self.assertEqual(set(cli.generated_file_rels(repo, manifest, config, 'link')), {*ARTEFACTS, '.cursor/rules/feature.mdc'})
        self.assertEqual(set(cli.generated_file_rels(repo, manifest, config, 'instructions')), {AGENTS_SKILL, TOML})


@needs_os_symlinks
class SkillsInThreeHostsTest(RoleCase):
    """Skills of `.github`, `.claude` and `.agents` with an explicit `variant` and the one `COMPOSITES_KEY`: `update_composites` loses no entry."""

    def registry(self, name):
        path = composed_root() / name
        return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}

    @link_mode('symlink')  # composites exist only with links: pinned, also for the child processes
    def test_the_three_hosts_share_the_composite_of_the_derived_set(self):
        self.checkout()
        repo = self.seeded_roles('hosts', 'pl')
        self.set_manifest(repo, language='en')
        self.configure(language='pl')
        self.run_command(repo)
        links = {rel: os.path.realpath(at(repo, rel)) for rel in (SKILL, GITHUB_SKILL, AGENTS_SKILL)}
        self.assertEqual(len(set(links.values())), 1, links)   # all three hosts take the same composite of the same set
        self.assertIn(f'{os.sep}.en{os.sep}', next(iter(links.values())))
        self.assert_artefact_language(repo, 'en', (SKILL, GITHUB_SKILL, AGENTS_SKILL))
        lang = self.registry('.projects.lang.json')
        self.assertEqual(len(lang), 1, lang)
        self.assertTrue(next(iter(lang)).endswith('#core,core-en'), lang)
        self.assertEqual(next(iter(lang.values())), {'feature': Path(next(iter(links.values()))).name})

    @link_mode('symlink')  # composites exist only with links: pinned, also for the child processes
    def test_two_sets_in_one_project_keep_both_entries(self):
        """A tracked `.claude` skill with the key `pl` (set `core,org`) and ignored `.github` / `.agents` skills with the machine `en`
        (`core,core-en,org`): both sets need a composite, one run, both registered, nothing dropped by `update_composites`."""
        self.checkout()
        org = self.layer_dir('org', 'org', {'skills/feature/org.md': 'org\n'})
        self.configure(language='pl', layers_extra=[('org', 'org', org)])
        repo = self.repo('two-sets', language='pl')
        self.run_command(repo)
        self.track(repo, (SKILL,))
        self.configure(language='en', layers_extra=[('org', 'org', org)])
        self.run_command(repo)
        targets = {rel: os.path.realpath(at(repo, rel)) for rel in (SKILL, GITHUB_SKILL, AGENTS_SKILL)}
        self.assertNotEqual(targets[SKILL], targets[GITHUB_SKILL])
        self.assertEqual(targets[GITHUB_SKILL], targets[AGENTS_SKILL])
        self.assert_artefact_language(repo, 'pl', (SKILL,))
        self.assert_artefact_language(repo, 'en', (GITHUB_SKILL, AGENTS_SKILL))
        plain, lang = self.registry('.projects.json'), self.registry('.projects.lang.json')
        self.assertEqual(plain, {str(repo.resolve()): {'feature': Path(targets[SKILL]).name}})
        self.assertEqual(list(lang.values()), [{'feature': Path(targets[GITHUB_SKILL]).name}])
        self.assertTrue(next(iter(lang)).endswith('#core,core-en,org'), lang)
        self.run_command(repo)   # a second run drops nothing either
        self.assertEqual((self.registry('.projects.json'), self.registry('.projects.lang.json')), (plain, lang))
        for rel in (SKILL, GITHUB_SKILL, AGENTS_SKILL):   # every link points to a composite that exists
            self.assertTrue((at(repo, rel) / 'SKILL.md').is_file(), rel)


class CopyModeKeyTest(RoleCase):
    """Copy mode (no composites): the counterpart of the tests pinned to symlink, and K9 for the key `en`."""

    def registry_files(self):
        return sorted(path.name for path in composed_root().glob('.projects*')), composed_root().exists()

    def test_a_skill_with_two_owners_and_the_key_en_is_copied_whole_without_a_composite(self):
        """Why the composite tests are pinned to symlink: a copy builds nothing in `composed/`, it takes every file of both owners itself."""
        for name, manifest, mode in (('method', {'sync': {'method': 'copy'}}, None), ('variable', {}, 'copy')):
            with self.subTest(by=name), link_mode(mode or 'symlink'):
                self.checkout()
                org = child(self.work, f'org-{name}')
                make_layer(org, 'org', 'org', {'skills/feature/org.md': 'org\n'})
                self.configure(language='pl', layers_extra=[('org', 'org', org)])
                repo = self.repo(f'two-owners-{name}', language='en', **manifest)
                self.run_command(repo)
                self.track(repo, (SKILL,))
                self.run_command(repo)
                for rel in (SKILL, GITHUB_SKILL, AGENTS_SKILL):
                    self.assertFalse(at(repo, rel).is_symlink(), rel)
                    self.assertEqual({path.name for path in at(repo, rel).iterdir()}, {'SKILL.md', 'extra.md', 'org.md'}, rel)
                    self.assertEqual(at(repo, f'{rel}/extra.md').read_text(encoding='utf-8'), 'extra\n')
                    self.assertEqual(at(repo, f'{rel}/org.md').read_text(encoding='utf-8'), 'org\n')
                self.assert_artefact_language(repo, 'en', (SKILL,))   # the tracked copy: the key
                self.assertFalse((composed_root() / '.projects.lang.json').exists())
                self.assertFalse(composed_root().exists(), self.registry_files())

    def test_the_key_en_changes_the_tracked_copies_once(self):
        """K9 with `sync.method: copy`: artefacts committed in Polish, the key `en` is added, the machine speaks `pl`."""
        self.checkout()
        repo = self.seeded_roles('k9-copy-en', 'pl', sync={'method': 'copy'})
        for rel in ARTEFACTS:
            self.assertFalse(at(repo, rel).is_symlink(), rel)   # control: real files and directories
        self.set_manifest(repo, language='en', sync={'method': 'copy'})
        self.configure(language='pl')
        out = self.run_command(repo)
        self.assert_artefact_language(repo, 'en')
        changed = {line[3:] for line in self.status(repo).splitlines()}
        for rel in ARTEFACTS:
            self.assertTrue(any(item == rel or item.startswith(rel + '/') for item in changed), f'{rel}: {changed} {out}')
        git(repo, 'add', '-u')
        commit(repo, 'translated')
        before = self.seen(repo)
        contents = {rel: self.words(repo, rel) for rel in ARTEFACTS}
        out = self.run_command(repo)
        self.assertEqual(self.status(repo), '', out)
        self.assertEqual(self.seen(repo), before)
        self.assertEqual({rel: self.words(repo, rel) for rel in ARTEFACTS}, contents)


class RolestateModuleTest(unittest.TestCase):
    def test_state_file_equals_the_one_of_the_cli(self):
        self.assertEqual(rolestate.STATE_FILE, cli.STATE_FILE)
        self.assertEqual(rolestate.ROLE_KEY, 'claude-agent')

    def test_the_module_imports_without_the_cli_and_without_a_cycle(self):
        code = ('import sys\n'
                'import skillsync_workflow.rolestate as r\n'
                'assert "skillsync_workflow.cli" not in sys.modules, sorted(m for m in sys.modules if m.startswith("skillsync_workflow"))\n'
                'import skillsync_workflow.quality\n')
        root = Path(__file__).resolve().parent.parent
        process = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, cwd=str(root), env={**os.environ, 'PYTHONPATH': str(root)})
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)


if __name__ == '__main__':
    unittest.main()
