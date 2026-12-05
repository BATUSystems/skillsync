"""The guard of the real state directories and linked worktrees (REALSTATE-GIT): work of another session in a worktree of a layer clone
writes into the `.git` of that clone and must not fail an unrelated test; a write into the clone itself still must."""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from layers_helpers import IsolatedTestCase, commit_file, git, real_state_difference, real_state_snapshot  # noqa: E402
from tmp_paths import child  # noqa: E402


class LinkedWorktreeTest(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        origin = self.make_repo()
        commit_file(origin, 'skill.md', 'x\n', 'base')
        self.watched = child(self.root, 'fake-real-state')
        self.clone = child(child(self.watched, 'layers'), 'core')
        self.clone.parent.mkdir(parents=True)
        subprocess.run(['git', 'clone', '-q', str(origin), str(self.clone)], check=True, capture_output=True)
        git(self.clone, 'config', 'user.name', 'Tester')
        git(self.clone, 'config', 'user.email', 'tester@example.invalid')
        git(self.clone, 'config', 'commit.gpgsign', 'false')
        self.linked = child(self.work, 'linked')
        patcher = mock.patch('layers_helpers.REAL_STATE_DIRS', (self.watched,))
        patcher.start()
        self.addCleanup(patcher.stop)

    def add_worktree(self, branch='feat/other'):
        git(self.clone, 'worktree', 'add', '-q', '--no-track', '-b', branch, str(self.linked), 'main')

    def difference_after(self, action):
        before = real_state_snapshot()
        action()
        return real_state_difference(before, real_state_snapshot())

    def test_a_commit_in_a_linked_worktree_is_not_a_write_of_the_test(self):
        self.add_worktree()
        self.assertEqual(self.difference_after(lambda: commit_file(self.linked, 'other.md', 'y\n', 'work of another session')), [])

    def test_a_worktree_added_on_a_new_branch_meanwhile_is_not_a_write_of_the_test(self):
        def work():
            self.add_worktree()
            commit_file(self.linked, 'other.md', 'y\n', 'work of another session')
        self.assertEqual(self.difference_after(work), [])

    def test_a_write_into_the_clone_is_still_detected(self):
        self.add_worktree()
        for name, action in {'commit': lambda: commit_file(self.clone, 'b.md', 'y\n', 'a write under guard'),
                             'config': lambda: git(self.clone, 'config', 'user.name', 'Somebody Else'),
                             'branch': lambda: git(self.clone, 'branch', 'feat/made-by-a-test'),
                             'layer file': lambda: (self.clone / 'skill.md').write_text('changed\n', encoding='utf-8'),
                             'hook': lambda: (self.clone / '.git' / 'hooks' / 'pre-commit').write_text('x\n', encoding='utf-8')}.items():
            with self.subTest(name):
                self.assertNotEqual(self.difference_after(action), [])

    def test_a_commit_in_the_clone_shows_its_branch_ref(self):
        self.add_worktree()
        lines = self.difference_after(lambda: commit_file(self.clone, 'b.md', 'y\n', 'a write under guard'))
        self.assertTrue(any('.git/refs/heads/main:' in line for line in lines), lines)

    def test_a_remote_tracking_ref_is_skipped_only_for_a_branch_of_a_linked_worktree(self):
        self.add_worktree()
        def push_like(branch):
            return lambda: git(self.clone, 'update-ref', f'refs/remotes/origin/{branch}', 'HEAD')
        self.assertEqual(self.difference_after(push_like('feat/other')), [])
        self.assertNotEqual(self.difference_after(push_like('feat/somebody')), [])


if __name__ == '__main__':
    unittest.main()
