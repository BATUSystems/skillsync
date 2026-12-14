"""FLAKE-UPS: the replace of a file the running dashboard reads is retried on Windows like the other writers (`locks.retry_transient`).

python3 -m unittest tests.test_skillsync_replace_retry

On Windows `os.replace` onto a file another thread has open (the observer of `dashboard serve` reads plans and run records at its pace) is
refused with `PermissionError` for that instant. Three writers of such files replaced without the retry: the plan status
(`status._set_doc_status`, the History buttons: HTTP 500 `serverError`), the closure line of a plan (`plan_closure._stamp_file`: a
warning and no line) and the checkpoint record (`runs._write`: the `checkpoint` command failed). The tests run on every system:
`locks._WINDOWS` is switched on and `os.replace` refuses the given number of times."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skillsync_workflow import dashboard_history, locks, plan_closure, runs  # noqa: E402
from skillsync_workflow import status as status_core  # noqa: E402

PLAN = 'docs/plans/2025-12-01-x.md'
RUN_PLAN = 'docs/plans/task.md'
RECORD = '.skillsync/runs/task.json'
SHA = 'b' * 40


def refusing(times):
    """`os.replace` that answers `PermissionError` (as Windows does while a reader has the target open) `times` times, then replaces."""
    real, calls = os.replace, []

    def replace(source, target):
        calls.append(target)
        if times is None or len(calls) <= times:
            raise PermissionError(13, 'Access is denied', str(source))
        return real(source, target)
    return replace, calls


class ReplaceCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='replace-retry-')).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        windows = mock.patch.object(locks, '_WINDOWS', True)
        windows.start()
        self.addCleanup(windows.stop)

    def put(self, rel, text):
        path = self.root.joinpath(*rel.split('/'))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))
        return path

    def assert_no_temporary(self, directory):
        # both shapes of a leftover: `tempfile.mkstemp(suffix='.tmp')` (plan status, closure) and `NamedTemporaryFile` (`tmp…`, run record)
        self.assertEqual([item.name for item in directory.iterdir() if item.name.endswith('.tmp') or item.name.startswith('tmp')], [])


class PlanStatusReplace(ReplaceCase):
    TEXT = '# Plan: X\n\nStatus: done\n\nTekst.\n'

    def archive(self, replace):
        path = self.put(PLAN, self.TEXT)
        sha = status_core.git_blob_sha(path.read_bytes())
        with mock.patch('os.replace', replace):
            return path, dashboard_history.change_status(self.root, PLAN, 'archive', sha, 'tab0', by='test')

    def test_one_refusal_of_the_replace_is_retried_and_the_plan_is_archived(self):
        replace, calls = refusing(1)
        path, result = self.archive(replace)
        self.assertEqual((result['from'], result['to'], result['auditFailed']), ('done', 'archived', False))
        self.assertIn('Status: archived', path.read_text(encoding='utf-8'))
        self.assertEqual(len(calls), 2, calls)
        self.assert_no_temporary(path.parent)

    def test_a_lasting_refusal_is_still_a_server_error_and_nothing_is_written(self):
        replace, calls = refusing(None)
        with mock.patch.object(locks, 'TRANSIENT_RETRY_SECONDS', 0.05), self.assertRaises(dashboard_history.HistoryError) as raised:
            self.archive(replace)
        self.assertEqual((raised.exception.http, raised.exception.code), (500, 'serverError'))
        plan = self.root.joinpath(*PLAN.split('/'))
        self.assertEqual(plan.read_text(encoding='utf-8'), self.TEXT)
        self.assertGreater(len(calls), 1, 'the refusal is retried before it is reported')
        self.assert_no_temporary(plan.parent)


class PlanClosureReplace(ReplaceCase):
    TEXT = '# Plan task\n\nStatus: done\nPrzebieg: task\n\n## Progress\n\n- [x] A-1 krok\n'

    def test_one_refusal_of_the_replace_is_retried_and_the_closure_line_is_written(self):
        path = self.put(RUN_PLAN, self.TEXT)
        replace, calls = refusing(1)
        with mock.patch('os.replace', replace):
            result, warnings = plan_closure.stamp_plan_closure(self.root, 'task', SHA, '2026-12-13')
        self.assertEqual((result, warnings), ({'path': RUN_PLAN, 'action': 'added'}, []))
        text = path.read_text(encoding='utf-8')
        self.assertIn('2026-12-13', text)
        self.assertIn(SHA, text)
        self.assertEqual(len(calls), 2, calls)
        self.assert_no_temporary(path.parent)


class RunRecordReplace(ReplaceCase):
    DATA = {'schema_version': 1, 'checkpoints': [{'step': 'P1', 'status': 'PASS'}]}

    def test_one_refusal_of_the_replace_is_retried_and_the_record_is_written(self):
        path = self.root.joinpath(*RECORD.split('/'))
        replace, calls = refusing(1)
        with mock.patch('os.replace', replace):
            runs._write(path, self.DATA)
        self.assertEqual(json.loads(path.read_text(encoding='utf-8')), self.DATA)
        self.assertEqual(len(calls), 2, calls)
        self.assert_no_temporary(path.parent)

    def test_without_windows_a_refusal_is_not_retried(self):
        path = self.root.joinpath(*RECORD.split('/'))
        replace, calls = refusing(1)
        with mock.patch.object(locks, '_WINDOWS', False), mock.patch('os.replace', replace), self.assertRaises(PermissionError):
            runs._write(path, self.DATA)
        self.assertEqual(len(calls), 1)
        self.assertFalse(path.exists())
        self.assert_no_temporary(path.parent)

    def test_an_error_other_than_a_refusal_is_not_retried(self):
        path = self.root.joinpath(*RECORD.split('/'))
        calls = []

        def full(source, target):
            calls.append(target)
            raise OSError(28, 'No space left on device')
        with mock.patch('os.replace', full), self.assertRaises(OSError):
            runs._write(path, self.DATA)
        self.assertEqual(len(calls), 1)
        self.assertFalse(path.exists())


if __name__ == '__main__':
    unittest.main()
