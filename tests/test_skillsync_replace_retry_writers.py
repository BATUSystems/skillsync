"""REPLACE-RETRY-2: six more replaces of a file a running server reads are retried on Windows (`locks.retry_transient`).

python3 -m unittest discover -s tests -p test_skillsync_replace_retry_writers.py

On Windows `os.replace` onto (or of) a file another thread has open is refused with `PermissionError` for that instant. The status page
reads the readiness report and the feedback store, the prototype server reads the chat offers and serves the theme files; the command that
writes them failed with "Access is denied" when the page looked at the same moment. The tests run on every system: `locks._WINDOWS` is
switched on and `os.replace` refuses the given number of times."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skillsync_workflow import cli, feedback, locks, prototype, quality  # noqa: E402

REPORT = {'status': 'BLOCKED', 'reason': 'broken plan', 'risk': 'high', 'areas': ['api'], 'issues': [], 'sections': ['risks'],
          'files': [{'file': 'a.py', 'exists': True}], 'note': 'Structural readiness only'}


def refusing(times):
    """`os.replace` that answers `PermissionError` (as Windows does while a reader has the file open) `times` times (None: always), then replaces."""
    real, calls = os.replace, []

    def replace(source, target):
        calls.append(target)
        if times is None or len(calls) <= times:
            raise PermissionError(13, 'Access is denied', str(source))
        return real(source, target)
    return replace, calls


class WriterCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='replace-writers-')).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        windows = mock.patch.object(locks, '_WINDOWS', True)
        windows.start()
        self.addCleanup(windows.stop)

    def leftovers(self, directory):
        """Temporary files of the writers: `mkstemp(suffix='.tmp')` (readiness, prototype) and `.<name>.<pid>.tmp` (feedback)."""
        return [item.name for item in directory.iterdir() if item.name.endswith('.tmp')]


class ReadinessReport(WriterCase):
    def test_one_refusal_is_retried_and_the_report_is_written(self):
        replace, calls = refusing(1)
        with mock.patch('os.replace', replace):
            rel = quality.write_readiness_report(self.root, 'RUN-1', REPORT)
        self.assertEqual(rel, '.skillsync/runs/RUN-1/readiness.md')
        report = self.root.joinpath('.skillsync', 'runs', 'RUN-1', 'readiness.md')
        self.assertIn('broken plan', report.read_text(encoding='utf-8'))
        self.assertEqual(len(calls), 2, calls)
        self.assertEqual(self.leftovers(report.parent), [])

    def test_a_lasting_refusal_is_raised_and_leaves_no_temporary_file(self):
        replace, calls = refusing(None)
        with mock.patch.object(locks, 'TRANSIENT_RETRY_SECONDS', 0.05), mock.patch('os.replace', replace), \
                self.assertRaises(PermissionError):
            quality.write_readiness_report(self.root, 'RUN-1', REPORT)
        directory = self.root.joinpath('.skillsync', 'runs', 'RUN-1')
        self.assertGreater(len(calls), 1, 'the refusal is retried before it is raised')
        self.assertFalse(directory.joinpath('readiness.md').exists())
        self.assertEqual(self.leftovers(directory), [])


class PrototypeAtomicWrite(WriterCase):
    def test_one_refusal_is_retried_and_the_file_is_replaced(self):
        path = self.root.joinpath('offer.json')
        path.write_text('{"old": true}\n', encoding='utf-8')
        replace, calls = refusing(1)
        with mock.patch('os.replace', replace):
            prototype.atomic_write(path, '{"new": true}\n')
        self.assertEqual(path.read_text(encoding='utf-8'), '{"new": true}\n')
        self.assertEqual(len(calls), 2, calls)
        self.assertEqual(self.leftovers(self.root), [])

    def test_without_windows_a_refusal_is_not_retried(self):
        path = self.root.joinpath('offer.json')
        path.write_text('{"old": true}\n', encoding='utf-8')
        replace, calls = refusing(1)
        with mock.patch.object(locks, '_WINDOWS', False), mock.patch('os.replace', replace), self.assertRaises(PermissionError):
            prototype.atomic_write(path, '{"new": true}\n')
        self.assertEqual(len(calls), 1)
        self.assertEqual(path.read_text(encoding='utf-8'), '{"old": true}\n')
        self.assertEqual(self.leftovers(self.root), [])


class FeedbackJson(WriterCase):
    def test_one_refusal_is_retried_and_the_json_is_written(self):
        path = self.root.joinpath('F1.json')
        replace, calls = refusing(1)
        with mock.patch('os.replace', replace):
            feedback.write_json_atomic(path, {'title': 'x'})
        self.assertEqual(json.loads(path.read_text(encoding='utf-8')), {'title': 'x'})
        self.assertEqual(len(calls), 2, calls)
        self.assertEqual(self.leftovers(self.root), [])

    def test_an_error_other_than_a_refusal_is_not_retried(self):
        path = self.root.joinpath('F1.json')
        calls = []

        def full(source, target):
            calls.append(target)
            raise OSError(28, 'No space left on device')
        with mock.patch('os.replace', full), self.assertRaises(OSError):
            feedback.write_json_atomic(path, {'title': 'x'})
        self.assertEqual(len(calls), 1)
        self.assertFalse(path.exists())
        self.assertEqual(self.leftovers(self.root), [])


class FeedbackSentSetAside(WriterCase):
    """`feedback send --replace` moves the record of the earlier send aside before it sends again (the page reads that record)."""

    def test_one_refusal_is_retried_and_the_record_is_set_aside(self):
        sent = self.root.joinpath('F1.sent.json')
        sent.write_text('{"id": 1}\n', encoding='utf-8')
        replace, calls = refusing(1)
        with mock.patch('os.replace', replace):
            moved = feedback._set_aside_sent(sent, 'F1')
        self.assertFalse(sent.exists())
        self.assertEqual(moved.parent, sent.parent)
        self.assertRegex(moved.name, r'^F1\.sent\.[0-9]{8}T[0-9]{6}-[0-9a-f]{6}\.json$')
        self.assertEqual(moved.read_text(encoding='utf-8'), '{"id": 1}\n')
        self.assertEqual(len(calls), 2, calls)


class LayerFileWrite(WriterCase):
    """`skillsync push` writes layer files; the status page serves some of them (the dashboard assets of a layer)."""

    def test_one_refusal_is_retried_and_the_layer_file_is_written(self):
        target = self.root.joinpath('dashboard.css')
        target.write_bytes(b'old')
        replace, calls = refusing(1)
        with mock.patch.object(cli, 'layer_file_target', return_value=target), mock.patch('os.replace', replace):
            written = cli.write_layer_file(object(), 'skills/dashboard/assets/dashboard.css', b'new')
        self.assertEqual(written, target)
        self.assertEqual(target.read_bytes(), b'new')
        self.assertEqual(len(calls), 2, calls)
        self.assertEqual(self.leftovers(self.root), [])


class QuestionsSetAside(WriterCase):
    """`prototype question migrate` without a trash tool renames the old `questions.json` beside itself (the prototype server reads it)."""

    def test_one_refusal_is_retried_and_the_old_file_is_renamed(self):
        old = self.root.joinpath('questions.json')
        old.write_text('{"operations": []}\n', encoding='utf-8')
        replace, calls = refusing(1)
        with mock.patch('shutil.which', return_value=None), mock.patch('os.replace', replace):
            outcome = prototype._move_to_trash(old)
        self.assertEqual(outcome, 'renamed:.questions.json.migrated')
        self.assertFalse(old.exists())
        self.assertEqual(self.root.joinpath('.questions.json.migrated').read_text(encoding='utf-8'), '{"operations": []}\n')
        self.assertEqual(len(calls), 2, calls)


if __name__ == '__main__':
    unittest.main()
