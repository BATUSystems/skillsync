"""CORE-2110-PLAN-READ-C: the gate of the tests, `doctor`, the branch of a tab, the stamp of the history and the change of a plan status read their files
through `doc_open` (no link on the way, the file that was opened is the file that is read). Each reader has a positive control (the same bytes as a regular
file below the project are seen), a link that is already there (S), a link put in place in the window after the check (L) and a deletion in the window (D).
The negative cases carry the weight: what is outside the project must never decide anything."""
import builtins
import contextlib
import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from skillsync_workflow import dashboard_history as history  # noqa: E402
from skillsync_workflow import doc_open, status  # noqa: E402
from skillsync_workflow.dashboard import http as dashboard_http  # noqa: E402
from skillsync_workflow.testing import test_gate  # noqa: E402
from layers_helpers import needs_os_symlinks  # noqa: E402

CANARY = 'CANARYOUTSIDE'
LINKS = needs_os_symlinks


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='plan-read-c-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / 'proj'
        self.root.mkdir()
        self.outside = self.tmp / 'outside'
        self.outside.mkdir()

    def put(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))   # bytes: no newline translation (the sha of a plan must be the same on Windows)
        return path

    @contextlib.contextmanager
    def window(self, target, change):
        """`change()` runs once, right before the first open of `target` by any reader of this repository (a plain `open`, `Path.read_*`, `doc_open`)."""
        fired = []

        def hit(path):
            if not fired and str(path) == str(target):
                fired.append(True)
                change()

        real_open, real_text, real_bytes, real_doc = builtins.open, pathlib.Path.read_text, pathlib.Path.read_bytes, doc_open.open_doc

        def op(file, *a, **k):
            if isinstance(file, (str, os.PathLike)):
                hit(os.fspath(file))
            return real_open(file, *a, **k)

        def rt(self_, *a, **k):
            hit(self_)
            return real_text(self_, *a, **k)

        def rb(self_, *a, **k):
            hit(self_)
            return real_bytes(self_, *a, **k)

        def od(root, target_, *a, **k):
            hit(target_)
            return real_doc(root, target_, *a, **k)
        with mock.patch.object(builtins, 'open', op), mock.patch.object(pathlib.Path, 'read_text', rt), \
                mock.patch.object(pathlib.Path, 'read_bytes', rb), mock.patch.object(doc_open, 'open_doc', od):
            yield fired

    def link_to_outside(self, path):
        def go():
            spare = path.with_name(path.name + '.lnk')
            spare.symlink_to(self.outside / 'secret')
            os.replace(spare, path)
        return go

    @staticmethod
    def delete(path):
        return lambda: path.unlink()


RECORD = {'checkpoints': [{'step': 'S1', 'status': 'PASS', 'no_tests': 'because'}]}


class RunRecord(Case):
    """C1: the record of a run feeds `waived_steps` and `passed_steps`; a record from outside the project must neither waive nor pass a step."""

    def setUp(self):
        super().setUp()
        self.record = self.root / '.skillsync' / 'runs' / 'r1.json'
        self.put(self.outside / 'secret', json.dumps(RECORD))

    def both(self):
        return test_gate.waived_steps(self.root, 'r1'), test_gate.passed_steps(self.root, 'r1')

    def test_control_a_regular_record_waives_and_passes(self):
        self.put(self.record, json.dumps(RECORD))
        self.assertEqual(self.both(), ({'S1': 'because'}, {'S1'}))

    @LINKS
    def test_a_link_that_is_already_there_waives_nothing(self):
        self.record.parent.mkdir(parents=True)
        self.record.symlink_to(self.outside / 'secret')
        self.assertEqual(self.both(), ({}, set()))

    @LINKS
    def test_a_link_put_in_place_in_the_window_waives_nothing(self):
        self.put(self.record, '{}')
        with self.window(self.record, self.link_to_outside(self.record)) as fired:
            result = self.both()
        self.assertTrue(fired)
        self.assertEqual(result, ({}, set()))

    def test_a_record_deleted_in_the_window_is_empty(self):
        self.put(self.record, json.dumps(RECORD))
        with self.window(self.record, self.delete(self.record)) as fired:
            result = self.both()
        self.assertTrue(fired)
        self.assertEqual(result, ({}, set()))


class RunRecordParity(Case):
    """What `_run_record` accepted before the reader changed: a record of at most 4 MiB, UTF-8, a JSON object; anything else is `{}`."""

    def read(self, data):
        path = self.root / '.skillsync' / 'runs' / 'r1.json'
        path.parent.mkdir(parents=True)
        path.write_bytes(data)
        return test_gate._run_record(self.root, 'r1')

    def test_control_an_object_is_read(self):
        self.assertEqual(self.read(b'{"a": 1}'), {'a': 1})

    def test_a_record_over_the_limit_is_empty(self):
        self.assertEqual(self.read(b'{"a": "' + b'x' * (4 * 1024 * 1024) + b'"}'), {})

    def test_a_record_that_is_not_utf8_is_empty(self):
        self.assertEqual(self.read(b'{"a": "\xff"}'), {})

    def test_a_record_that_is_not_an_object_is_empty(self):
        self.assertEqual(self.read(b'[1, 2]'), {})


class DoctorFindings(Case):
    """C2: `angular.json` and `package.json` decide only the finding `tests-reporter-missing`; a file outside the project must not silence it."""

    def setUp(self):
        super().setUp()
        self.angular = self.put(self.root / 'angular.json', '{"projects": {}}')
        self.package = self.root / 'package.json'

    def missing(self):
        return any('tests-reporter-missing' in text for _, text in test_gate.doctor_findings(self.root))

    def test_control_a_regular_package_with_a_reporter_silences_the_finding(self):
        self.put(self.package, '{"devDependencies": {"jest-junit": "1"}}')
        self.assertFalse(self.missing())

    def test_control_a_package_without_a_reporter_leaves_the_finding(self):
        self.put(self.package, '{}')
        self.assertTrue(self.missing())

    @LINKS
    def test_an_angular_json_that_is_a_link_is_skipped_and_nothing_is_judged(self):
        self.angular.unlink()
        self.put(self.outside / 'secret', '{"reporters": ["junit"]}')
        self.angular.symlink_to(self.outside / 'secret')
        self.assertEqual(test_gate.doctor_findings(self.root), [])   # a link is no `angular.json`: no project to judge (a link whose content is read would give the same list: it pins the skip)

    @LINKS
    def test_an_angular_json_swapped_for_a_link_in_the_window_ends_the_check_without_an_error(self):
        self.put(self.outside / 'secret', '{"reporters": ["junit"]}')
        with self.window(self.angular, self.link_to_outside(self.angular)) as fired:
            found = test_gate.doctor_findings(self.root)
        self.assertTrue(fired)
        self.assertEqual(found, [])

    @LINKS
    def test_a_package_that_is_a_link_is_skipped(self):
        self.put(self.outside / 'secret', '{"devDependencies": {"jest-junit": "1"}}')
        self.package.symlink_to(self.outside / 'secret')
        self.assertTrue(self.missing())

    @LINKS
    def test_a_package_put_in_place_as_a_link_in_the_window_is_skipped(self):
        self.put(self.outside / 'secret', '{"devDependencies": {"jest-junit": "1"}}')
        self.put(self.package, '{}')
        with self.window(self.package, self.link_to_outside(self.package)) as fired:
            missing = self.missing()
        self.assertTrue(fired)
        self.assertTrue(missing)

    def test_a_package_deleted_in_the_window_leaves_the_finding_to_be_judged(self):
        self.put(self.package, '{"devDependencies": {"jest-junit": "1"}}')
        with self.window(self.package, self.delete(self.package)) as fired:
            missing = self.missing()
        self.assertTrue(fired)
        self.assertTrue(missing)


class BranchOfATab(Case):
    """C3: the branch comes from `HEAD` in the git directory; a `HEAD` that is a link is no branch."""

    def setUp(self):
        super().setUp()
        self.git = self.root / '.git'
        self.head = self.git / 'HEAD'
        self.put(self.outside / 'secret', f'ref: refs/heads/{CANARY}\n')

    def test_control_a_regular_head_names_the_branch(self):
        self.put(self.head, f'ref: refs/heads/{CANARY}\n')
        self.assertEqual(dashboard_http.Board._branch(self.git), CANARY)

    @LINKS
    def test_a_head_that_is_a_link_is_no_branch(self):
        self.git.mkdir()
        self.head.symlink_to(self.outside / 'secret')
        self.assertIsNone(dashboard_http.Board._branch(self.git))

    @LINKS
    def test_a_head_put_in_place_as_a_link_in_the_window_is_no_branch(self):
        self.put(self.head, 'ref: refs/heads/main\n')
        with self.window(self.head, self.link_to_outside(self.head)) as fired:
            branch = dashboard_http.Board._branch(self.git)
        self.assertTrue(fired)
        self.assertIsNone(branch)

    def test_a_head_deleted_in_the_window_is_no_branch(self):
        self.put(self.head, 'ref: refs/heads/main\n')
        with self.window(self.head, self.delete(self.head)) as fired:
            branch = dashboard_http.Board._branch(self.git)
        self.assertTrue(fired)
        self.assertIsNone(branch)


class StampOfTheHistory(Case):
    """C4: `.git` of a linked worktree is a file naming its git directory; that file and `commondir` are read without a link on the way."""

    def setUp(self):
        super().setUp()
        self.gd = self.outside / 'gd'
        self.put(self.gd / 'HEAD', 'ref: refs/heads/x\n')
        self.put(self.gd / 'commondir', '.')
        self.put(self.outside / 'secret', f'gitdir: {self.gd}\n')
        self.dot_git = self.root / '.git'

    def head_stamp(self):
        return history._git_stamp(self.root, [])[1][0]   # the stat of `HEAD` of the git directory the stamp settled on

    def test_a_relative_gitdir_with_dots_names_the_git_directory(self):
        gd = self.root / 'meta' / 'wt1'
        self.put(gd / 'HEAD', 'ref: refs/heads/x\n')
        self.put(gd / 'commondir', '..')
        self.put(self.root / 'meta' / 'packed-refs', '')
        sub = self.root / 'sub'
        self.put(sub / '.git', 'gitdir: ../meta/wt1\n')
        stamp = history._git_stamp(sub, [])[1]
        self.assertIsNotNone(stamp[0])   # HEAD of the git directory
        self.assertIsNotNone(stamp[3])   # packed-refs of the common directory (`commondir` is `..`)

    def test_control_a_regular_git_file_names_the_git_directory(self):
        self.put(self.dot_git, f'gitdir: {self.gd}\n')
        self.assertIsNotNone(self.head_stamp())

    @LINKS
    def test_a_git_file_that_is_a_link_names_nothing(self):
        self.dot_git.symlink_to(self.outside / 'secret')
        self.assertIsNone(self.head_stamp())

    @LINKS
    def test_a_git_file_put_in_place_as_a_link_in_the_window_names_nothing(self):
        self.put(self.dot_git, f'gitdir: {self.root / "nowhere"}\n')
        with self.window(self.dot_git, self.link_to_outside(self.dot_git)) as fired:
            stamp = self.head_stamp()
        self.assertTrue(fired)
        self.assertIsNone(stamp)

    def common_stamp(self, regular):
        gd = self.root / 'gitdir-here'
        self.put(gd / 'HEAD', 'ref: refs/heads/x\n')
        common = self.outside / 'common'
        self.put(common / 'packed-refs', '')
        if regular:
            self.put(gd / 'commondir', str(common))
        else:
            self.put(self.outside / 'cd', str(common))
            (gd / 'commondir').symlink_to(self.outside / 'cd')
        self.put(self.dot_git, f'gitdir: {gd}\n')
        return history._git_stamp(self.root, [])[1][3]   # `packed-refs` of the common directory the stamp settled on

    def test_control_a_regular_commondir_names_the_common_directory(self):
        self.assertIsNotNone(self.common_stamp(True))

    @LINKS
    def test_a_commondir_that_is_a_link_is_not_followed(self):
        self.assertIsNone(self.common_stamp(False))


PLAN = '# Plan\n\nStatus: done\n\n- [x] S1 done\n'


class ChangeOfAPlanStatus(Case):
    """C5: a plan that is swapped for a link between the check and the read is not read, whatever its sha."""

    def setUp(self):
        super().setUp()
        self.plan = self.root / 'docs' / 'plans' / 'p.md'
        self.put(self.outside / 'secret', PLAN)
        self.sha = status.git_blob_sha(PLAN.encode())

    def change(self):
        return history._locked_change(self.root, 'docs/plans/p.md', 'archive', self.sha, 'main', 'test', 'tester', None)

    def test_control_a_regular_plan_with_the_sha_is_archived(self):
        self.put(self.plan, PLAN)
        self.assertEqual(self.change()['to'], 'archived')

    @LINKS
    def test_a_plan_put_in_place_as_a_link_in_the_window_is_refused_and_not_written(self):
        self.put(self.plan, PLAN.replace('S1 done', 'S1 other'))   # the path check passes; the sha of the outside file is the one asked for
        with self.window(self.plan, self.link_to_outside(self.plan)) as fired:
            with self.assertRaises(history.HistoryError) as caught:
                self.change()
        self.assertTrue(fired)
        self.assertEqual(caught.exception.code, 'planGone')
        self.assertEqual((self.outside / 'secret').read_text(encoding='utf-8'), PLAN)

    def test_a_plan_deleted_in_the_window_is_gone(self):
        self.put(self.plan, PLAN)
        with self.window(self.plan, self.delete(self.plan)) as fired:
            with self.assertRaises(history.HistoryError) as caught:
                self.change()
        self.assertTrue(fired)
        self.assertEqual(caught.exception.code, 'planGone')


@unittest.skipUnless(shutil.which('git'), 'git is not installed')
class WorktreeGitdir(Case):
    """C6: the checkouts the milestone watcher stats come from `worktrees/<id>/gitdir` of the common directory; a `gitdir` that is a link names none."""

    def setUp(self):
        super().setUp()
        import test_skillsync_milestone_page as mp
        self.mp = mp
        self.source = mp.project(self.tmp)
        self.git('init', '-q', '-b', 'main')
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'demo')
        self.side = self.tmp / 'side'
        self.git('worktree', 'add', '-q', '-b', 'side', str(self.side))
        entries = sorted((self.source / '.git' / 'worktrees').iterdir())
        self.gitdir = entries[0] / 'gitdir'

    def git(self, *args):
        import subprocess
        subprocess.run(['git', '-c', 'commit.gpgsign=false', *args], cwd=self.source, check=True, capture_output=True, env=self.mp.GIT_ENV, timeout=60)

    def checkouts(self):
        board = dashboard_http.Board(self.source, prototype_port=1)
        board._ms_watch = None
        return [Path(path) for path, _ in board._milestone_watch()[1]]

    def test_control_a_regular_gitdir_names_the_checkout(self):
        self.assertIn(self.side, self.checkouts())

    @LINKS
    def test_a_gitdir_that_is_a_link_names_no_checkout(self):
        self.put(self.outside / 'secret', str(self.outside / 'co' / '.git') + '\n')
        self.gitdir.unlink()
        self.gitdir.symlink_to(self.outside / 'secret')
        found = self.checkouts()
        self.assertNotIn(self.outside / 'co', found)
        self.assertNotIn(self.side, found)

    @LINKS
    def test_a_gitdir_put_in_place_as_a_link_in_the_window_names_no_checkout(self):
        self.put(self.outside / 'secret', str(self.outside / 'co' / '.git') + '\n')
        with self.window(self.gitdir, self.link_to_outside(self.gitdir)) as fired:
            found = self.checkouts()
        self.assertTrue(fired)
        self.assertNotIn(self.outside / 'co', found)


if __name__ == '__main__':
    unittest.main()
