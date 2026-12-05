"""CORE-2700-DASH F7.8: `layers.main_worktree` asks git only when the files do not settle the answer.

Every case compares it with the answer of `git rev-parse` alone (`git_only`, the code without the shortcut), also after the layout or the
environment changed, and counts the git processes: none for a plain checkout, one at every call for the rest (a linked worktree too), and two more only when a
line end in a path makes the one answer ambiguous (LINKAGE-GIT)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from skillsync_workflow import layers  # noqa: E402
from layers_helpers import needs_posix  # noqa: E402


def git_only(path):
    common = layers._git_text(path, 'rev-parse', '--git-common-dir')
    own = layers._git_text(path, 'rev-parse', '--git-dir')
    if not common or not own or common.returncode or own.returncode:
        return None
    # what git prints, relative to the directory it ran in (nothing is written there)
    common_dir = Path(os.path.join(path, common.stdout.strip())).resolve()
    own_dir = Path(os.path.join(path, own.stdout.strip())).resolve()
    if common_dir == own_dir:
        return None
    return common_dir.parent if common_dir.name == '.git' else common_dir


class MainWorktree(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix='main-worktree-')).resolve()
        self.addCleanup(shutil.rmtree, self.base, True)
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        for name in [name for name in os.environ if name.startswith('GIT_')]:
            del os.environ[name]
        os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_CEILING_DIRECTORIES=str(self.base.parent))
        self.main = self.base / 'main'
        self.linked = self.base / 'linked'
        self.repository(self.main)
        self.git(self.main, 'worktree', 'add', '-q', '-b', 'side', str(self.linked))

    def git(self, cwd, *args):
        subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'commit.gpgsign=false', *args],
                       cwd=str(cwd), check=True, capture_output=True, timeout=60)

    def repository(self, path, *args):
        path.mkdir()
        self.git(path, 'init', '-q', '-b', 'main', *args)
        self.git(path, 'commit', '-q', '--allow-empty', '-m', 'first')

    def asked(self, path):
        """`(answer, git processes)` of `main_worktree`."""
        real = layers._git_text
        with mock.patch.object(layers, '_git_text', side_effect=real) as counted:
            answer = layers.main_worktree(path)
        return answer, counted.call_count

    def check(self, path, processes):
        """The answer is the one of git, with that number of processes."""
        want = git_only(path)
        answer, count = self.asked(path)
        self.assertEqual((str(answer), count), (str(want), processes), str(path))
        return answer

    def test_a_plain_checkout_needs_no_process(self):
        self.assertIsNone(self.check(self.main, 0))
        self.assertIsNone(self.check(str(self.main), 0))
        self.git(self.main, 'checkout', '-q', '--detach')
        self.assertIsNone(self.check(self.main, 0))

    def test_a_linked_worktree_is_asked_every_time(self):
        for _ in range(2):
            self.assertEqual(self.check(self.linked, 1), self.main)

    def test_a_pruned_worktree_is_not_a_worktree_any_more(self):
        self.check(self.linked, 1)
        shutil.rmtree(self.main / '.git/worktrees/linked')
        self.assertIsNone(self.check(self.linked, 1))

    def test_a_separate_git_directory_is_not_a_linked_worktree(self):
        path = self.base / 'separate'
        self.repository(path, '--separate-git-dir', str(self.base / 'separate.git'))
        self.assertIsNone(self.check(path, 1))

    def test_a_bare_repository_asks_git(self):
        bare = self.base / 'bare.git'
        self.git(self.base, 'clone', '-q', '--bare', str(self.main), str(bare))
        for _ in range(2):
            self.assertIsNone(self.check(bare, 1))
        beside = self.base / 'beside'
        self.git(bare, 'worktree', 'add', '-q', str(beside), 'side')
        self.assertEqual(self.check(beside, 1), bare)
        self.assertEqual(self.check(beside, 1), bare)

    def test_a_directory_without_git_asks_git(self):
        plain = self.base / 'plain'
        plain.mkdir()
        for _ in range(2):
            self.assertIsNone(self.check(plain, 1))
        self.assertIsNone(self.check(self.base / 'missing', 1))

    def test_a_subfolder_asks_git(self):
        for root, want in ((self.main, None), (self.linked, self.main)):
            (root / 'sub').mkdir()
            for _ in range(2):
                self.assertEqual(self.check(root / 'sub', 1), want)

    def test_an_incomplete_git_directory_is_left_to_git(self):
        """Git passes such a `.git` by and finds the linked worktree above it."""
        inner = self.linked / 'inner'
        (inner / '.git').mkdir(parents=True)
        (inner / '.git/HEAD').write_text('ref: refs/heads/main\n', encoding='utf-8')
        self.assertEqual(self.check(inner, 1), self.main)
        (inner / '.git/objects').mkdir()
        (inner / '.git/refs').mkdir()
        self.assertIsNone(self.check(inner, 0))
        (inner / '.git/HEAD').write_text('nothing\n', encoding='utf-8')
        self.assertEqual(self.check(inner, 1), self.main)

    def test_a_commondir_in_the_git_directory_is_left_to_git(self):
        other = self.base / 'other'
        self.repository(other)
        (other / '.git/commondir').write_text(str(self.main / '.git') + '\n', encoding='utf-8')
        self.assertEqual(self.check(other, 1), self.main)

    def test_the_variables_of_git_are_followed(self):
        other = self.base / 'other'
        self.repository(other)
        values = {'GIT_DIR': self.main / '.git/worktrees/linked', 'GIT_COMMON_DIR': other / '.git', 'GIT_WORK_TREE': other,
                  'GIT_OBJECT_DIRECTORY': self.base / 'no-objects'}
        for name, value in values.items():
            for path in (self.main, self.linked):
                with self.subTest(name=name, path=path.name):
                    before = str(git_only(path))
                    with mock.patch.dict(os.environ, {name: str(value)}):
                        want = git_only(path)
                        answer, count = self.asked(path)
                        self.assertEqual(str(answer), str(want))
                        self.assertEqual(count, 1)
                    self.assertEqual(str(self.asked(path)[0]), before)

    def test_a_submodule_is_not_a_linked_worktree(self):
        other = self.base / 'other'
        self.repository(other)
        self.git(self.main, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(other), 'module')
        self.assertIsNone(self.check(self.main / 'module', 1))

    def test_a_path_with_a_space_and_a_relative_path(self):
        spaced = self.base / 'with space'
        self.git(self.main, 'worktree', 'add', '-q', '--detach', str(spaced))
        self.assertEqual(self.check(spaced, 1), self.main)
        previous = os.getcwd()
        os.chdir(self.base)
        self.addCleanup(os.chdir, previous)
        self.assertEqual(self.check(Path('linked'), 1), self.main)
        self.assertIsNone(self.check(Path('main'), 0))

    @needs_posix
    def test_a_line_end_in_a_path_asks_for_each_directory_alone(self):
        main = self.base / 'two\nlines'
        self.repository(main)
        tree = self.base / 'tree'
        self.git(main, 'worktree', 'add', '-q', '--detach', str(tree))
        self.assertEqual(self.check(tree, 3), main)


if __name__ == '__main__':
    unittest.main()
