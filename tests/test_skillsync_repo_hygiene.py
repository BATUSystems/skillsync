"""Strażnik higieny publicznego rdzenia: specyfikacje, plany zadań, milestone'y i plan wydań nie są śledzone w repozytorium.

Te pliki żyją poza rdzeniem (repozytorium operacyjne); do rdzenia trafia kod, dokumentacja bieżącej wersji,
wiedza domenowa i lekcje. Test działa na każdym PR w CI (`git ls-files`). W CI (zmienne `CI` albo `GITHUB_ACTIONS`) brak gita
lub błąd gita to FAIL, nie pominięcie; lokalnie bez gita test pomija się z powodem.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FORBIDDEN = ('docs/specs', 'docs/plans', 'docs/milestones', 'docs/releases.md')
# odwołanie do konkretnego (datowanego) pliku specyfikacji albo planu; ogólna konwencja katalogów projektu (`docs/specs/*.md`) jest dozwolona
DATED = re.compile(r'docs/(?:specs|plans)/[0-9]{4}-[0-9]{2}-[0-9]{2}[A-Za-z0-9_.-]*')
IN_CI = bool(os.environ.get('CI') or os.environ.get('GITHUB_ACTIONS'))


def tracked(*prefixes, cwd=REPO):
    """Śledzone pliki pod prefiksami albo None, gdy gita nie ma lub `git ls-files` się nie powiódł."""
    git = shutil.which('git')
    if not git:
        return None
    done = subprocess.run([git, 'ls-files', '-z', '--', *prefixes], cwd=str(cwd), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=60)
    if done.returncode != 0:
        return None
    return [name for name in done.stdout.decode('utf-8', 'replace').split('\0') if name]


class RepoHygieneTests(unittest.TestCase):
    def need(self, files):
        if files is None:
            if IN_CI:
                self.fail('w CI musi działać git ls-files (brak gita albo błąd gita): strażnik nic by nie sprawdził')
            self.skipTest('brak gita albo katalog nie jest checkoutem repozytorium')
        return files

    def test_no_tracked_specs_or_plans(self):
        files = self.need(tracked(*FORBIDDEN))
        self.assertEqual(files, [], 'specyfikacje, plany, milestone\'y i plan wydań nie należą do publicznego rdzenia (trzymaj je w repozytorium operacyjnym): '
                         + ', '.join(files))

    def test_no_references_to_dated_specs_or_plans_outside_tests(self):
        # `tests/` zostaje poza kontrolą: dane syntetyczne testów (katalogi tymczasowe projektów) używają takich nazw
        files = self.need(tracked('.'))
        hits = []
        for name in files:
            if name.startswith('tests/'):
                continue
            try:
                text = (REPO / name).read_text(encoding='utf-8')
            except (OSError, UnicodeDecodeError):
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if DATED.search(line):
                    hits.append('%s:%d' % (name, number))
        self.assertEqual(hits, [], 'odwołania do specyfikacji i planów, których rdzeń nie przechowuje (użyj opisu bez ścieżki): ' + ', '.join(hits[:20]))

    def test_the_dated_reference_pattern_matches_what_it_should(self):
        self.assertTrue(DATED.search('plan docs/plans/2026-11-05-warstwy-generator.md (K1)'))
        self.assertTrue(DATED.search('`docs/specs/2026-01-02-a.md`'))
        self.assertFalse(DATED.search('katalog docs/specs/*.md w projekcie'))
        self.assertFalse(DATED.search('--spec docs/specs/zwroty.md'))

    def test_the_guard_lists_nested_files_of_a_directory_prefix(self):
        # kontrola: prefiks katalogu bez gwiazdki zwraca pliki zagnieżdżone, a na tym opiera się strażnik
        files = self.need(tracked('tests'))
        if not files:
            self.skipTest('katalog tests nie jest jeszcze śledzony (przed pierwszym commitem)')
        self.assertIn('tests/test_skillsync_repo_hygiene.py', files)

    def test_the_guard_flags_a_spec_in_a_scratch_repository(self):
        with tempfile.TemporaryDirectory(prefix='hygiene-') as tmp:
            git = shutil.which('git')
            if not git:
                self.need(None)
            subprocess.run([git, 'init', '-q', tmp], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
            (Path(tmp) / 'docs' / 'specs' / 'zagniezdzony').mkdir(parents=True)
            spec = Path(tmp) / 'docs' / 'specs' / 'zagniezdzony' / 'plik ze spacją.md'
            spec.write_text('x\n', encoding='utf-8')
            subprocess.run([git, 'add', '--', str(spec.relative_to(tmp))], cwd=tmp, check=True, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=60)
            files = self.need(tracked(*FORBIDDEN, cwd=tmp))
            self.assertEqual(files, ['docs/specs/zagniezdzony/plik ze spacją.md'])
            self.assertEqual(tracked('docs/plans', cwd=tmp), [], 'control: a directory without tracked files is clean')


    def check_ignore(self, path):
        git = shutil.which('git')
        if not git:
            self.need(None)
        from skillsync_workflow.specs import _git_env
        done = subprocess.run([git, 'check-ignore', '--no-index', '-v', '--', path], cwd=str(REPO),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, env=_git_env())
        return done.returncode, done.stdout.decode('utf-8', 'replace')

    def test_root_gitignore_ignores_specs_and_plans(self):
        for path in ('docs/specs/x.md', 'docs/plans/x.md', 'docs/milestones/M1-demo.md', 'docs/milestones/README.md', 'docs/releases.md'):
            code, out = self.check_ignore(path)
            self.assertEqual(code, 0, f'{path} musi być ignorowany: {out}')
            self.assertTrue(out.startswith('.gitignore:'), f'{path}: reguła ma pochodzić z .gitignore w korzeniu: {out}')

    def test_the_milestone_entries_are_anchored_to_the_root(self):
        for path in ('tests/fixtures/milestone/input/docs/milestones/M1-demo.md', 'tests/fixtures/milestone/input/docs/releases.md',
                     'docs/domain/releases.md'):
            code, out = self.check_ignore(path)
            self.assertEqual(code, 1, f'{path} nie może być ignorowany: {out}')

    def test_the_guard_flags_milestones_and_the_release_plan_in_a_scratch_repository(self):
        git = shutil.which('git')
        if not git:
            self.need(None)
        with tempfile.TemporaryDirectory(prefix='hygiene-') as tmp:
            subprocess.run([git, 'init', '-q', tmp], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
            (Path(tmp) / 'docs' / 'milestones').mkdir(parents=True)
            (Path(tmp) / 'docs' / 'milestones' / 'M1-demo.md').write_text('x\n', encoding='utf-8')
            (Path(tmp) / 'docs' / 'releases.md').write_text('x\n', encoding='utf-8')
            subprocess.run([git, 'add', '--', 'docs'], cwd=tmp, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
            self.assertEqual(sorted(self.need(tracked(*FORBIDDEN, cwd=tmp))), ['docs/milestones/M1-demo.md', 'docs/releases.md'])

    def test_a_project_that_ignores_specs_and_plans_keeps_milestones_tracked(self):
        # K15: ignorowanie specyfikacji i planów nie obejmuje milestone'ów ani planu wydań
        git = shutil.which('git')
        if not git:
            self.need(None)
        from skillsync_workflow import cli
        from skillsync_workflow.specs import _git_env, specs_info
        with tempfile.TemporaryDirectory(prefix='hygiene-') as tmp:
            run = {'cwd': tmp, 'stdout': subprocess.PIPE, 'stderr': subprocess.PIPE, 'timeout': 60, 'env': _git_env()}
            subprocess.run([git, 'init', '-q'], check=True, **run)
            (Path(tmp) / '.gitignore').write_text('/docs/specs/\n/docs/plans/\n', encoding='utf-8')
            # wszystkie wpisy, które generator sam dopisuje do plików .gitignore projektu
            cli.ensure_gitignore(Path(tmp) / '.github')
            cli.ensure_root_gitignore(Path(tmp))
            cli.ensure_root_gitignore(Path(tmp), entry='.mcp.json')
            manifest = {'hooks': {'stop_tests': True}}
            with unittest.mock.patch.object(cli, 'resolve_roles', return_value=['implementer']), \
                    unittest.mock.patch.object(cli, 'project_skills', return_value=['feature', 'milestone']) as expanded:
                cli.ensure_claude_gitignore(Path(tmp) / '.claude', cli.claude_gitignore_entries(manifest, {}))
            expanded.assert_called_once()
            self.assertIn('CLAUDE.md', (Path(tmp) / '.gitignore').read_text(encoding='utf-8'))
            self.assertIn('skills/milestone', (Path(tmp) / '.claude' / '.gitignore').read_text(encoding='utf-8'))
            self.assertEqual(specs_info(Path(tmp), {}), {'tracked': False, 'archive': None, 'source': 'gitignore'})
            (Path(tmp) / 'docs' / 'milestones').mkdir(parents=True)
            (Path(tmp) / 'docs' / 'specs').mkdir()
            for path in (Path(tmp) / 'docs' / 'milestones' / 'M1-demo.md', Path(tmp) / 'docs' / 'releases.md',
                         Path(tmp) / 'docs' / 'specs' / 'x.md'):
                path.write_text('x\n', encoding='utf-8')
            subprocess.run([git, 'add', '-A'], check=True, **run)
            done = subprocess.run([git, 'ls-files', '-z', '--', 'docs'], check=True, **run)
            self.assertEqual(sorted(name for name in done.stdout.decode('utf-8').split('\0') if name),
                             ['docs/milestones/M1-demo.md', 'docs/releases.md'])

    def test_specs_info_detects_the_core_as_untracked(self):
        from skillsync_workflow.specs import specs_info
        self.need([] if shutil.which('git') else None)
        self.assertEqual(specs_info(REPO, {}), {'tracked': False, 'archive': None, 'source': 'gitignore'})

    def test_fixtures_with_specs_and_plans_are_not_ignored_and_stay_tracked(self):
        files = self.need(tracked('tests/fixtures'))
        fixtures = [f for f in files if re.search(r'/docs/(?:specs|plans)/', f)]
        self.assertTrue(fixtures, 'fikstury dashboardu ze specami i planami muszą być śledzone')
        for path in fixtures:
            code, out = self.check_ignore(path)
            self.assertEqual(code, 1, f'fikstura {path} nie może być ignorowana: {out}')


if __name__ == '__main__':
    unittest.main()
