"""`skillsync status` as a one-shot command: the environment secrets are read once per call (`common.secrets_scope`), and the scope
is closed when the command returns, also after an error."""
import contextlib
import io
import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow import common, milestone_cli, milestone_source, status  # noqa: E402
from tests.test_skillsync_workflow import WorkflowFixture  # noqa: E402


class StatusReadsTheEnvironmentSecretsOnce(WorkflowFixture):
    def setUp(self):
        super().setUp()
        # joined at run time: a literal secret-like value in a test file is a finding of the leak guard
        self.secret = '-'.join(('value', 'of', 'the', 'environment', 'secret'))
        environ = mock.patch.dict(os.environ, {'DEPLOY_TOKEN': self.secret})
        environ.start()
        self.addCleanup(environ.stop)
        for number in range(3):
            self.write(f'docs/plans/2026-01-0{number + 1}-x.md', f'# Plan {self.secret}\n\nStatus: draft\n')

    @contextlib.contextmanager
    def counted_reads(self):
        """One spy on every module that holds the name of the reader."""
        spy = mock.Mock(wraps=common._environment_secrets)
        with mock.patch.object(common, '_environment_secrets', spy), mock.patch.object(milestone_cli, '_environment_secrets', spy), \
                mock.patch.object(milestone_source, '_environment_secrets', spy):
            yield spy

    def run_status(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = status._cmd_status(SimpleNamespace(path=str(self.root), json=True))
        return code, out.getvalue()

    def test_one_read_per_call_and_no_open_scope_after_the_return(self):
        with self.counted_reads() as spy:
            for call in (1, 2):
                code, text = self.run_status()
                self.assertEqual(code, 0, text)
                self.assertEqual(spy.call_count, call)
                self.assertIsNone(common._SECRETS_SCOPE.get())
        self.assertEqual(len(json.loads(text)['plans']), 3)
        self.assertNotIn(self.secret, text)

    def test_a_blocked_report_closes_the_scope(self):
        with self.counted_reads() as spy, mock.patch.object(status, 'project_status', side_effect=ValueError(self.secret)):
            code, text = self.run_status()
        self.assertEqual((code, json.loads(text)['status'], spy.call_count), (2, 'BLOCKED', 1), text)
        self.assertNotIn(self.secret, text)
        self.assertIsNone(common._SECRETS_SCOPE.get())

    def test_an_unexpected_error_closes_the_scope(self):
        with mock.patch.object(status, 'project_status', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                self.run_status()
        self.assertIsNone(common._SECRETS_SCOPE.get())


if __name__ == '__main__':
    unittest.main()
