"""MASK-5 S5: on Windows `os.environ` upper-cases every name, so `githubPat` became `GITHUBPAT` and `environment_name` (which splits camelCase) no longer saw `pat`.
`common._environment_items` reads the names from the environment block of the process there (`_windows_environment`, `GetEnvironmentStringsW`). The unit tests
run everywhere with a substituted reader; the tests of the real reader run on Windows only (skipped elsewhere, category windows-only)."""
import os
import subprocess
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from skillsync_workflow import common  # noqa: E402
from skillsync_workflow.common import redact  # noqa: E402
from skillsync_workflow.secret_words import environment_name  # noqa: E402


sys.path.insert(0, str(Path(__file__).resolve().parent))   # tests/: secret_env
from secret_env import clean_environ  # noqa: E402


def setUpModule():
    """MASK-TESTENV: the module runs without the secrets of the machine (`tests/secret_env.py`); its own patches of `os.environ` add to that."""
    patcher = clean_environ()
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


ROOT = Path(__file__).resolve().parent.parent
VALUE = 'Zk3' + 'mQp9' + 'Lw2x'
WINDOWS = types.SimpleNamespace(platform='win32')
LINUX = types.SimpleNamespace(platform='linux')


def block(items):
    return mock.patch.object(common, '_windows_environment', return_value=items)


class TheNamesAreTheirCase(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': os.devnull + '.absent'})   # not the config of this machine
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_upper_case_name_is_not_a_secret_but_the_original_is(self):
        self.assertFalse(environment_name('GITHUBPAT'))
        self.assertTrue(environment_name('githubPat'))

    def test_a_variable_with_a_camel_case_name_is_masked_on_windows(self):
        with mock.patch.object(common, 'sys', WINDOWS), block([('githubPat', VALUE)]), mock.patch.dict(os.environ, {'GITHUBPAT': VALUE}):
            self.assertEqual(redact(f'a {VALUE} b'), 'a [REDACTED] b')

    def test_without_the_block_the_upper_case_name_is_what_there_is(self):
        with mock.patch.object(common, 'sys', WINDOWS), block([]), mock.patch.dict(os.environ, {'GITHUBPAT': VALUE}):
            self.assertEqual(redact(f'a {VALUE} b'), f'a {VALUE} b')

    def test_a_variable_that_only_os_environ_has_is_still_read(self):
        with mock.patch.object(common, 'sys', WINDOWS), block([('PATH', 'x')]), mock.patch.dict(os.environ, {'DB_PASSWORD': VALUE}):
            self.assertEqual(redact(f'a {VALUE} b'), 'a [REDACTED] b')

    def test_a_block_that_cannot_be_read_leaves_os_environ_alone(self):
        with mock.patch.object(common, 'sys', WINDOWS), mock.patch.object(common, '_windows_environment', side_effect=OSError('x')), \
                mock.patch.dict(os.environ, {'DB_PASSWORD': VALUE}):
            self.assertEqual(redact(f'a {VALUE} b'), 'a [REDACTED] b')

    def test_the_block_is_not_read_off_windows(self):
        with mock.patch.object(common, 'sys', LINUX), mock.patch.object(common, '_windows_environment', return_value=[]) as reader, \
                mock.patch.dict(os.environ, {'DB_PASSWORD': VALUE}):
            self.assertEqual(redact(f'a {VALUE} b'), 'a [REDACTED] b')
        reader.assert_not_called()

    def test_the_listed_names_of_redact_env_match_the_original_case_too(self):
        with mock.patch.object(common, 'sys', WINDOWS), block([('DeployCode', VALUE)]), \
                mock.patch.object(common, '_configured_redact_env', return_value=frozenset({'deploycode'})):
            self.assertEqual(redact(f'a {VALUE} b'), 'a [REDACTED] b')


@unittest.skipUnless(sys.platform == 'win32', 'windows-only: the environment block of the process')
class TheRealBlock(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': os.devnull + '.absent'})   # not the config of this machine
        patcher.start()
        self.addCleanup(patcher.stop)

    def child(self, code, **variables):
        env = {key: value for key, value in os.environ.items()}
        env.update(variables)
        code = f'import sys; sys.path.insert(0, {str(ROOT)!r}); ' + code   # not `-I`: it would ignore the path as well
        result = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, timeout=60, cwd=str(ROOT))
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_a_character_outside_the_bmp_does_not_cut_the_block(self):
        out = self.child(f'from skillsync_workflow import common; print(dict(common._windows_environment())["githubPat"])',
                         AAstral='\U0001f600' + 'x', githubPat=VALUE)
        self.assertEqual(out, VALUE)

    def test_the_names_keep_their_case(self):
        out = self.child('from skillsync_workflow import common; print(dict(common._windows_environment())["githubPat"])', githubPat=VALUE)
        self.assertEqual(out, VALUE)

    def test_a_camel_case_variable_is_masked(self):
        out = self.child(f'from skillsync_workflow.common import redact; print(redact("a {VALUE} b"))', githubPat=VALUE)
        self.assertEqual(out, 'a [REDACTED] b')

    def test_the_drive_entries_are_not_variables(self):
        names = [name for name, _ in common._windows_environment()]
        self.assertTrue(len(names) > 0, 'the block has variables')
        self.assertEqual([name for name in names if not name or name.startswith('=')], [])   # secrets-guard: no values (names of the block only)

    def test_the_block_holds_what_os_environ_holds(self):
        # A variable with an empty value is not compared: on Windows `os.putenv(name, '')` removes it from the block while `os.environ` keeps it,
        # and `mock.patch.dict` restores `os.environ` by clear + update, so after any such patch an empty variable of the start block (CI sets
        # `GITHUB_ACTION_REF` and `PLAN_MODULES` empty) is in `os.environ` only. An empty value is never a secret (`redact` masks 8+ characters).
        block_names = {name.casefold() for name, _ in common._windows_environment()}
        self.assertEqual(sorted({name.casefold() for name, value in os.environ.items() if value} - block_names), [])   # secrets-guard: no values (names)

    def test_an_empty_variable_leaves_the_block_after_a_restore_and_is_not_compared(self):
        """The case of CI (PR #124): an empty variable in the start block, `os.environ` restored by `mock.patch.dict`, the comparison of the test above."""
        out = self.child('import os; from unittest import mock; from skillsync_workflow import common; '
                         'names = lambda: {n.casefold() for n, _ in common._windows_environment()}; '
                         'start = "emptyvar" in names(); p = mock.patch.dict(os.environ, {"X_TMP": "1"}); p.start(); p.stop(); '
                         'after = "emptyvar" in names(); '
                         'left = sorted({n.casefold() for n, v in os.environ.items() if v} - names()); '
                         'print(start, after, "EMPTYVAR" in os.environ, left)', EMPTYVAR='')
        self.assertEqual(out, 'True False True []')


if __name__ == '__main__':
    unittest.main()
