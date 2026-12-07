"""Is a small file a tracked link that git wrote as text (LINKAGE-GIT)? `checked_out_link` decides whether `link` may delete the file.

`reference` is the frozen answer of the code that asked `git hash-object` for every file. `checked_out_link` and `checked_out_links` give the
same answer in every case, except where `reference` took the name for a pathspec: the answer is for the exact name only (LINK-PATHSPEC)."""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow import common  # noqa: E402
from layers_helpers import LayersCase, commit, git, needs_fifo, needs_mode_enforcement, needs_os_symlinks, needs_posix, write  # noqa: E402

TARGET = b'../../library/skills/alpha'


def reference(path):
    """The answer of the code before LINKAGE-GIT, kept here unchanged on purpose."""
    path = Path(path)
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
            return False
        process = subprocess.run(['git', '-C', str(path.parent), 'ls-files', '-s', '--', path.name], capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    fields = process.stdout.split(b'\t', 1)[0].split()
    if process.returncode or len(fields) != 3 or fields[0] != b'120000' or fields[2] != b'0':
        return False
    try:
        same = subprocess.run(['git', '-C', str(path.parent), 'hash-object', '--no-filters', '--', path.name], capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return same.returncode == 0 and same.stdout.strip() == fields[1]


class LinkCheck(unittest.TestCase):
    object_format = None

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix='link-check-')).resolve()
        self.addCleanup(shutil.rmtree, self.base, True)
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        for name in [name for name in os.environ if name.startswith('GIT_')]:
            del os.environ[name]
        os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_CEILING_DIRECTORIES=str(self.base))
        self.repo = self.repository(self.base / 'repo')
        self.host = self.repo / 'skills'
        self.host.mkdir()

    def git(self, cwd, *args, data=None):
        return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'commit.gpgsign=false', *args],
                              cwd=str(cwd), input=data, check=True, capture_output=True, timeout=60).stdout.strip()

    def repository(self, path, *args):
        path.mkdir(parents=True)
        self.git(path, 'init', '-q', '-b', 'main', *args)
        self.git(path, 'config', 'core.autocrlf', 'false')
        self.git(path, 'config', 'core.symlinks', 'false')
        return path

    def blob(self, content, repo=None):
        return self.git(repo or self.repo, 'hash-object', '-w', '--no-filters', '--stdin', data=content).decode()

    def index(self, rel, content, mode='120000', repo=None):
        """An index entry `rel` (relative to the repository) with the blob of `content`."""
        repo = repo or self.repo
        self.git(repo, 'update-index', '--add', '--cacheinfo', f'{mode},{self.blob(content, repo)},{rel}')

    def link_as_text(self, name='alpha', content=TARGET, disk=None, mode='120000'):
        """Index entry `skills/<name>` and the file on disk (`disk`, by default the same bytes)."""
        self.index(f'skills/{name}', content, mode)
        path = self.host / name
        path.write_bytes(content if disk is None else disk)
        return path

    def check(self, path, expected, batch=None):
        """`reference` and `checked_out_link` say `expected`; `checked_out_links` says `batch` (default: the same)."""
        path = Path(path)
        self.assertEqual((reference(path), common.checked_out_link(path)), (expected, expected), path.name)
        wanted = expected if batch is None else batch
        self.assertEqual(common.checked_out_links(path.parent, [path.name]), {path.name} if wanted else set(), path.name)


class SameAnswer(LinkCheck):
    def test_a_link_written_as_text(self):
        self.check(self.link_as_text(), True)

    def test_an_own_file_over_a_tracked_link(self):
        self.check(self.link_as_text(disk=b'my own file'), False)

    def test_an_added_end_of_line(self):
        self.check(self.link_as_text(disk=TARGET + b'\n'), False)

    def test_crlf_with_autocrlf_and_attributes(self):
        path = self.link_as_text(content=b'a\nb', disk=b'a\r\nb')
        self.git(self.repo, 'config', 'core.autocrlf', 'true')
        (self.repo / '.gitattributes').write_bytes(b'* text eol=crlf\n')
        self.check(path, False)

    def test_an_empty_file(self):
        self.check(self.link_as_text('empty', content=b''), True)
        self.check(self.link_as_text('emptied', disk=b''), False)

    def test_the_size_limit(self):
        self.check(self.link_as_text('full', content=b'x' * 4096), True)
        self.check(self.link_as_text('over', content=b'x' * 4097), False)

    def test_an_untracked_file(self):
        path = self.host / 'own'
        path.write_bytes(TARGET)
        self.check(path, False)

    def test_other_modes_with_the_same_blob(self):
        self.check(self.link_as_text('plain', mode='100644'), False)
        self.check(self.link_as_text('executable', mode='100755'), False)
        self.check(self.link_as_text('gitlink', mode='160000'), False)

    def test_a_conflict_with_link_stages(self):
        sha = self.blob(TARGET)
        lines = ''.join(f'120000 {sha} {stage}\tskills/alpha\n' for stage in (1, 2, 3))
        self.git(self.repo, 'update-index', '--index-info', data=lines.encode())
        path = self.host / 'alpha'
        path.write_bytes(TARGET)
        self.check(path, False)

    @needs_os_symlinks
    def test_a_real_symlink(self):
        self.index('skills/alpha', TARGET)
        path = self.host / 'alpha'
        path.symlink_to(TARGET.decode())
        self.check(path, False)
        # a symlink to a file with exactly the bytes of the blob: still a link, not a link written as text
        (self.host / 'bytes').write_bytes(TARGET)
        path.unlink()
        path.symlink_to('bytes')
        self.check(path, False)

    @needs_fifo
    def test_a_fifo(self):
        self.index('skills/alpha', TARGET)
        os.mkfifo(self.host / 'alpha')
        self.check(self.host / 'alpha', False)

    @needs_mode_enforcement
    def test_an_unreadable_file_does_not_change_the_others(self):
        closed, open_ = self.link_as_text('closed'), self.link_as_text('open')
        closed.chmod(0)
        self.addCleanup(closed.chmod, 0o600)
        self.check(closed, False)
        self.assertEqual(common.checked_out_links(self.host, ['closed', 'open', 'missing']), {'open'})
        self.assertTrue(common.checked_out_link(open_))

    def test_a_broken_index(self):
        path = self.link_as_text()
        (self.repo / '.git/index').write_bytes(b'not an index')
        self.check(path, False)

    def test_a_timeout_of_git(self):
        path = self.link_as_text()
        with mock.patch.object(common.subprocess, 'run', side_effect=subprocess.TimeoutExpired('git', 10)):
            self.check(path, False)

    def test_a_failing_hash_object_no_longer_matters(self):
        """Intended difference (1) of LINKAGE-GIT: the old code needed a `git hash-object` per file and answered no when it failed or timed
        out; the new answer comes from the bytes of the file, which are exactly the blob of the link in the index."""
        path, own = self.link_as_text(), self.link_as_text('own', disk=b'my own file')
        real = subprocess.run
        for failure in (subprocess.TimeoutExpired('git', 10), OSError('no process')):
            def run(args, *more, **named):
                if 'hash-object' in args:
                    raise failure
                return real(args, *more, **named)
            with mock.patch.object(subprocess, 'run', side_effect=run):
                self.assertEqual((reference(path), common.checked_out_link(path)), (False, True))
                self.assertEqual((reference(own), common.checked_out_link(own)), (False, False))
                self.assertEqual(common.checked_out_links(self.host, ['alpha', 'own']), {'alpha'})

    def test_index_flags(self):
        skipped, assumed = self.link_as_text('skipped'), self.link_as_text('assumed')
        self.git(self.repo, 'update-index', '--skip-worktree', 'skills/skipped')
        self.git(self.repo, 'update-index', '--assume-unchanged', 'skills/assumed')
        self.check(skipped, True)
        self.check(assumed, True)

    def test_a_directory_without_git(self):
        plain = self.base / 'plain'
        plain.mkdir()
        (plain / 'alpha').write_bytes(TARGET)
        self.check(plain / 'alpha', False)

    @needs_os_symlinks
    def test_a_host_directory_that_links_into_another_repository(self):
        other = self.repository(self.base / 'other')
        self.index('alpha', TARGET, repo=other)
        (other / 'alpha').write_bytes(TARGET)
        linked = self.repo / 'linked'
        linked.symlink_to(other, target_is_directory=True)
        self.check(linked / 'alpha', True)

    def test_a_nested_repository(self):
        nested = self.repository(self.host / 'nested')
        self.index('alpha', TARGET, repo=nested)
        (nested / 'alpha').write_bytes(TARGET)
        self.check(nested / 'alpha', True)

    def only_the_pathspec_matched(self, path):
        """`reference` says yes because git matched another entry; the file itself is not in the index, so it is not a link."""
        self.assertEqual((reference(path), common.checked_out_link(path), common.checked_out_links(path.parent, [path.name])),
                         (True, False, set()), path.name)

    def test_a_name_that_is_a_directory_in_the_index(self):
        """The pathspec `alpha` also names `alpha/inner`; the file `alpha` is not that link."""
        self.index('skills/alpha/inner', TARGET)
        (self.host / 'alpha').write_bytes(TARGET)
        self.only_the_pathspec_matched(self.host / 'alpha')

    def test_another_letter_case(self):
        self.index('skills/Alpha', TARGET)
        (self.host / 'alpha').write_bytes(TARGET)
        expected = reference(self.host / 'alpha')   # a case-insensitive file system and `core.ignorecase` decide
        if sys.platform.startswith('linux'):
            self.assertFalse(expected)
        self.assertFalse(common.checked_out_link(self.host / 'alpha'))
        self.assertEqual(common.checked_out_links(self.host, ['alpha']), set())

    def test_git_dir_in_the_environment(self):
        path = self.link_as_text()
        other = self.repository(self.base / 'other')
        with mock.patch.dict(os.environ, {'GIT_DIR': str(other / '.git')}):
            self.check(path, False)

    def test_names_with_a_space_and_outside_ascii(self):
        self.check(self.link_as_text('with space'), True)
        self.check(self.link_as_text('zazolc-żółć'), True)

    @needs_posix
    def test_a_name_that_only_matches_as_a_pathspec_is_not_the_link(self):
        """`ls-files -- a[1]` also matches the tracked `a1`: the own file `a[1]` with the same bytes is still not that link."""
        self.link_as_text('a1')
        for name in ('a[1]', 'a*', 'a?'):
            path = self.host / name
            path.write_bytes(TARGET)
            self.only_the_pathspec_matched(path)
        path = self.host / ':x'
        path.write_bytes(TARGET)
        self.assertFalse(common.checked_out_link(path))

    def test_a_link_with_pattern_characters_is_found_by_its_own_entry(self):
        """The link `a[1]` beside the file `a1` in the index: `reference` read the entry of `a1`, which sorts first, and said no."""
        self.index('skills/a1', b'something else', mode='100644')
        path = self.link_as_text('a[1]')
        self.assertEqual((reference(path), common.checked_out_link(path), common.checked_out_links(self.host, ['a[1]'])),
                         (False, True, {'a[1]'}))

    def test_a_sha256_repository(self):
        try:
            repo = self.repository(self.base / 'sha256', '--object-format=sha256')
        except subprocess.CalledProcessError:
            self.skipTest('this git cannot create a SHA-256 repository')
        self.index('alpha', TARGET, repo=repo)
        (repo / 'alpha').write_bytes(TARGET)
        self.check(repo / 'alpha', True)
        (repo / 'alpha').write_bytes(b'own')
        self.check(repo / 'alpha', False)


class Reading(LinkCheck):
    @needs_fifo
    def test_a_file_that_became_a_fifo_after_the_size_check_neither_blocks_nor_counts(self):
        """The read itself refuses what is not a regular file: a FIFO reads as empty, and the empty blob is in the index."""
        self.index('skills/alpha', b'')
        os.mkfifo(self.host / 'alpha')
        answers = []
        with mock.patch.object(common, '_link_candidate', return_value=True):
            worker = threading.Thread(target=lambda: answers.extend([common.checked_out_link(self.host / 'alpha'),
                                                                    common.checked_out_links(self.host, ['alpha'])]), daemon=True)
            worker.start()
            worker.join(20)
        self.assertFalse(worker.is_alive(), 'the read waits for a writer of the FIFO')
        self.assertEqual(answers, [False, set()])

    def test_a_file_that_grew_after_the_size_check_is_not_a_link(self):
        path = self.link_as_text(content=b'x' * 4096, disk=b'x' * 4096 + b'more')
        with mock.patch.object(common, '_link_candidate', return_value=True):
            self.assertFalse(common.checked_out_link(path))
            self.assertEqual(common.checked_out_links(self.host, ['alpha']), set())

    def test_one_process_for_a_directory_and_none_without_candidates(self):
        for name in ('a', 'b', 'c'):
            self.link_as_text(name)
        real, calls = subprocess.run, []
        with mock.patch.object(common.subprocess, 'run', side_effect=lambda *a, **k: (calls.append(a[0]), real(*a, **k))[1]):
            self.assertEqual(common.checked_out_links(self.host, ['a', 'b', 'c']), {'a', 'b', 'c'})
            self.assertEqual([call[3:] for call in calls], [['ls-files', '-s', '-z']])
            calls.clear()
            self.assertEqual(common.checked_out_links(self.host, ['missing']), set())
            self.assertEqual(common.checked_out_links(self.repo / 'no-such-host', ['a']), set())
            (self.host / 'over').write_bytes(b'x' * 4097)
            self.assertEqual(common.checked_out_links(self.host, ['over']), set())
            self.assertFalse(common.checked_out_link(self.host / 'over'))
            self.assertEqual(calls, [])
            self.assertTrue(common.checked_out_link(self.host / 'a'))
            self.assertEqual([call[3:] for call in calls], [['ls-files', '-s', '-z']])


class LinkLeavesThem(LayersCase):
    """`skillsync link` on a project whose index has links that the names of own files match only as pathspecs."""

    def setUp(self):
        super().setUp()
        core = self.layer_dir('core', 'core', {'skills/foo/SKILL.md': '---\nname: foo\ndescription: d\n---\nfoo\n'})
        self.write_config([('core', 'core', core)], [(['**'], ['core'])])
        self.proj = self.project('clients/acme/app')
        write(self.proj / '.github' / '.skillsync.yaml', 'skills: [foo]\n')
        git(self.proj, 'init', '-q', '-b', 'main')
        git(self.proj, 'config', 'user.email', 'dev@example.test')
        git(self.proj, 'config', 'user.name', 'Dev')
        git(self.proj, 'config', 'core.symlinks', 'false')
        self.host = self.proj / '.github' / 'skills'
        self.host.mkdir(parents=True)

    def track_links(self, *names):
        source = self.work / 'target'
        source.write_bytes(TARGET)
        sha = git(self.proj, 'hash-object', '-w', '--no-filters', str(source)).stdout.strip()
        for name in names:
            git(self.proj, 'update-index', '--add', '--cacheinfo', f'120000,{sha},.github/skills/{name}')
        commit(self.proj, 'links')

    def test_an_obsolete_own_file_stays(self):
        self.track_links('note1', 'folder/inner')
        for name in ('note[1]', 'folder'):
            (self.host / name).write_bytes(TARGET)
        process = self.cli('link', str(self.proj))
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        for name in ('note[1]', 'folder'):
            self.assertTrue((self.host / name).is_file() and (self.host / name).read_bytes() == TARGET, name)

    def test_an_own_file_in_the_place_of_a_skill_stays(self):
        """The place of the skill `foo` holds an own file; the index has only `foo/inner`."""
        self.track_links('foo/inner')
        (self.host / 'foo').write_bytes(TARGET)
        process = self.cli('link', str(self.proj))
        self.assertTrue((self.host / 'foo').is_file() and (self.host / 'foo').read_bytes() == TARGET, process.stdout + process.stderr)
        self.assertEqual(process.returncode, 1, process.stdout + process.stderr)   # reported, not taken over


if __name__ == '__main__':
    unittest.main()
