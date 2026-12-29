"""MASK-5 WIN: the block of the environment of the process (`GetEnvironmentStringsW`) is read once per state of `os.environ`, not at every `redact`.
A secret that is set (or removed) while the process runs changes `os.environ`, so it changes the key and the block is read again. The tests run everywhere
with a substituted reader and `sys.platform` of Windows; the real block is measured on a Windows machine (see the spec, "Wynik K2 Windows")."""
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from skillsync_workflow import common  # noqa: E402
from skillsync_workflow.common import redact  # noqa: E402


sys.path.insert(0, str(Path(__file__).resolve().parent))   # tests/: secret_env
from secret_env import clean_environ  # noqa: E402


def setUpModule():
    """MASK-TESTENV: the module runs without the secrets of the machine (`tests/secret_env.py`); its own patches of `os.environ` add to that."""
    patcher = clean_environ()
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


VALUE = 'Zk3' + 'mQp9' + 'Lw2x'
OTHER = 'Qv8' + 'nTy4' + 'Hd7r'
WINDOWS = types.SimpleNamespace(platform='win32')


class Reader:
    """A substituted `_windows_environment` that counts its reads."""

    def __init__(self, items):
        self.items, self.reads = list(items), 0

    def __call__(self):
        self.reads += 1
        return list(self.items)


class TheBlockIsReadOnceForAStateOfOsEnviron(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': os.devnull + '.absent'})   # not the config of this machine
        patcher.start()
        self.addCleanup(patcher.stop)
        windows = mock.patch.object(common, 'sys', WINDOWS)
        windows.start()
        self.addCleanup(windows.stop)
        self.reader = Reader([('githubPat', VALUE)])
        reader = mock.patch.object(common, '_windows_environment', self.reader)
        reader.start()
        self.addCleanup(reader.stop)

    def test_a_series_of_calls_without_a_change_reads_the_block_once(self):
        with mock.patch.dict(os.environ, {'GITHUBPAT': VALUE}):
            for _ in range(5):
                self.assertEqual(redact(f'a {VALUE} b'), 'a [REDACTED] b')
        self.assertEqual(self.reader.reads, 1)

    def test_a_secret_set_after_the_first_call_is_masked_in_the_next(self):
        with mock.patch.dict(os.environ, {'GITHUBPAT': VALUE}):
            self.assertEqual(redact(f'a {VALUE} {OTHER} b'), 'a [REDACTED] ' + OTHER + ' b')
            self.reader.items.append(('deployToken', OTHER))
            with mock.patch.dict(os.environ, {'DEPLOYTOKEN': OTHER}):
                self.assertEqual(redact(f'a {VALUE} {OTHER} b'), 'a [REDACTED] [REDACTED] b')
        self.assertEqual(self.reader.reads, 2)

    def test_a_secret_removed_after_the_first_call_is_not_masked_any_more(self):
        with mock.patch.dict(os.environ, {'GITHUBPAT': VALUE}):
            self.assertEqual(redact(f'a {VALUE} b'), 'a [REDACTED] b')
        self.reader.items.clear()
        self.assertEqual(redact(f'a {VALUE} b'), f'a {VALUE} b')

    def test_a_changed_value_of_a_variable_is_read_again(self):
        with mock.patch.dict(os.environ, {'GITHUBPAT': VALUE}):
            redact(f'a {VALUE} b')
        self.reader.items[:] = [('githubPat', OTHER)]
        with mock.patch.dict(os.environ, {'GITHUBPAT': OTHER}):
            self.assertEqual(redact(f'a {VALUE} {OTHER} b'), f'a {VALUE} [REDACTED] b')

    def test_the_camel_case_name_survives_the_memory(self):
        with mock.patch.dict(os.environ, {'GITHUBPAT': VALUE}):
            redact('x')
            self.assertEqual(redact(f'a {VALUE} b'), 'a [REDACTED] b')
            self.assertEqual(self.reader.reads, 1)

    def test_a_block_that_cannot_be_read_is_not_remembered(self):
        failing = mock.Mock(side_effect=OSError('x'))
        with mock.patch.object(common, '_windows_environment', failing), mock.patch.dict(os.environ, {'DB_PASSWORD': VALUE}):
            self.assertEqual(redact(f'a {VALUE} b'), 'a [REDACTED] b')
            self.assertEqual(redact(f'a {VALUE} b'), 'a [REDACTED] b')
        self.assertEqual(failing.call_count, 2)
        with mock.patch.dict(os.environ, {'GITHUBPAT': VALUE}):
            self.assertEqual(redact(f'a {VALUE} b'), 'a [REDACTED] b')
        self.assertEqual(self.reader.reads, 1)

    def test_another_reader_is_another_memory(self):
        with mock.patch.dict(os.environ, {'GITHUBPAT': VALUE}):
            redact('x')
            second = Reader([])
            with mock.patch.object(common, '_windows_environment', second):
                self.assertEqual(redact(f'a {VALUE} b'), f'a {VALUE} b')
            self.assertEqual(second.reads, 1)


class OffWindowsThereIsNoMemory(unittest.TestCase):
    def test_the_block_is_not_read_and_nothing_is_remembered(self):
        with mock.patch.object(common, 'sys', types.SimpleNamespace(platform='linux')), \
                mock.patch.object(common, '_windows_environment', return_value=[]) as reader, mock.patch.dict(os.environ, {'DB_PASSWORD': VALUE}):
            for _ in range(3):
                self.assertEqual(redact(f'a {VALUE} b'), 'a [REDACTED] b')
        reader.assert_not_called()




class TheResultIsRememberedForTheSameState(unittest.TestCase):
    """The secrets are computed from the environment once per state (`os.environ`, `redact.env`, the reader), not at every `redact`."""

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': os.devnull + '.absent'})
        patcher.start()
        self.addCleanup(patcher.stop)
        for target, value in (('sys', WINDOWS),):
            patch = mock.patch.object(common, target, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.reader = Reader([('githubPat', VALUE)])
        patch = mock.patch.object(common, '_windows_environment', self.reader)
        patch.start()
        self.addCleanup(patch.stop)
        common._SECRETS_MEMO[:] = []
        common._ENVIRONMENT_BLOCK[:] = []
        self.addCleanup(common._SECRETS_MEMO.clear)
        self.addCleanup(common._ENVIRONMENT_BLOCK.clear)

    def spy(self):
        return mock.patch.object(common, '_environment_items', wraps=common._environment_items)

    def test_the_items_are_walked_once_for_a_series_of_calls(self):
        with mock.patch.dict(os.environ, {'GITHUBPAT': VALUE}), self.spy() as items:
            for _ in range(5):
                self.assertTrue(VALUE in common._environment_secrets(), 'the secret is listed')
        self.assertEqual(items.call_count, 1)

    def test_a_change_of_os_environ_computes_the_result_again(self):
        with mock.patch.dict(os.environ, {'GITHUBPAT': VALUE}):
            self.assertFalse(OTHER in common._environment_secrets(), 'the secret is not listed')
            self.reader.items.append(('deployToken', OTHER))
            with mock.patch.dict(os.environ, {'DEPLOYTOKEN': OTHER}):
                self.assertTrue(OTHER in common._environment_secrets(), 'the secret is listed')
            self.reader.items.pop()
            self.assertFalse(OTHER in common._environment_secrets(), 'the secret is not listed')

    def test_a_change_of_the_configured_names_computes_the_result_again(self):
        with mock.patch.dict(os.environ, {'GITHUBPAT': VALUE, 'PLAIN_NAME': OTHER}):
            with mock.patch.object(common, '_configured_redact_env', return_value=frozenset()):
                self.assertFalse(OTHER in common._environment_secrets(), 'the secret is not listed')
            with mock.patch.object(common, '_configured_redact_env', return_value=frozenset({'plain_name'})):
                self.assertTrue(OTHER in common._environment_secrets(), 'the secret is listed')

    def test_the_caller_cannot_change_what_is_remembered(self):
        with mock.patch.dict(os.environ, {'GITHUBPAT': VALUE}):
            common._environment_secrets().clear()           # the result that was computed
            common._environment_secrets().clear()           # the result taken from the memory
            self.assertTrue(VALUE in common._environment_secrets(), 'the secret is listed')

    def test_an_unreadable_block_is_not_remembered(self):
        def broken():
            raise OSError('no block')
        with mock.patch.dict(os.environ, {'DEPLOY_TOKEN': VALUE}), mock.patch.object(common, '_windows_environment', broken), self.spy() as items:
            for _ in range(3):
                self.assertTrue(VALUE in common._environment_secrets(), 'the secret is listed')
        self.assertEqual(items.call_count, 3)

    def test_the_items_come_from_the_snapshot_of_the_key(self):
        with mock.patch.dict(os.environ, {'GITHUBPAT': VALUE}):
            seen = []
            real = common._environment_items
            with mock.patch.object(common, '_environment_items', side_effect=lambda snapshot=None: seen.append(snapshot) or real(snapshot)):
                common._environment_secrets()
        self.assertEqual(len(seen), 1)
        self.assertTrue(isinstance(seen[0], tuple), 'the memory holds a tuple')

    def test_there_is_no_memory_outside_windows(self):
        with mock.patch.object(common, 'sys', types.SimpleNamespace(platform='linux')), mock.patch.dict(os.environ, {'DEPLOY_TOKEN': VALUE}), self.spy() as items:
            for _ in range(3):
                common._environment_secrets()
        self.assertEqual(items.call_count, 3)
        self.assertEqual(len(common._SECRETS_MEMO), 0)


if __name__ == '__main__':
    unittest.main()
