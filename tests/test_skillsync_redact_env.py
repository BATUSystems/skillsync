"""MASK-5 S4: the key `redact.env` of the machine config (`common.redact_env_names`, `_configured_redact_env`): names of environment variables whose values
`redact` masks whatever the name. Fail-safe: a bad config never makes `redact` raise and the built-in rules stay. All secrets are composed at run time."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from skillsync_workflow import common, retro  # noqa: E402
from skillsync_workflow.common import redact, redact_env_names  # noqa: E402


sys.path.insert(0, str(Path(__file__).resolve().parent))   # tests/: secret_env
from secret_env import clean_environ  # noqa: E402


def setUpModule():
    """MASK-TESTENV: the module runs without the secrets of the machine (`tests/secret_env.py`); its own patches of `os.environ` add to that."""
    patcher = clean_environ()
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


MESSAGE = 'Machine config: redact.env must be a list of non-empty environment variable names'
VALUE = 'Zk3' + 'mQp9' + 'Lw2x'          # 11 characters, no name of a secret anywhere near it
SHORT = 'Zk3mQp9'                         # 7 characters
PASSWORD_LINE = 'password=' + 'hunter2hunter2'


class Config(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'config.yaml'
        self.addCleanup(setattr, common, '_REDACT_ENV_CACHE', (None, frozenset()))
        common._REDACT_ENV_CACHE = (None, frozenset())

    def write(self, text):
        self.path.write_text(text, encoding='utf-8')

    def env(self, **variables):
        patcher = mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': str(self.path), **variables})
        patcher.start()
        self.addCleanup(patcher.stop)


class Masking(Config):
    def test_a_listed_name_masks_its_value_whatever_the_name(self):
        self.write('redact:\n  env: [DEPLOY_CODE, STRIPE_WHSEC]\n')
        self.env(DEPLOY_CODE=VALUE, STRIPE_WHSEC='Pq8' + 'wE5rT7y', OTHER_SETTING='Hd4' + 'jKl0Mn6b')
        self.assertEqual(redact(f'a {VALUE} b Pq8wE5rT7y c Hd4jKl0Mn6b'), 'a [REDACTED] b [REDACTED] c Hd4jKl0Mn6b')

    def test_the_names_are_compared_without_case(self):
        self.write('redact:\n  env: [deploy_code]\n')
        self.env(DEPLOY_CODE=VALUE)
        self.assertEqual(redact(f'x {VALUE} y'), 'x [REDACTED] y')

    def test_a_value_shorter_than_eight_characters_is_not_masked(self):
        self.write('redact:\n  env: [DEPLOY_CODE]\n')
        self.env(DEPLOY_CODE=SHORT)
        self.assertEqual(redact(f'x {SHORT} y'), f'x {SHORT} y')

    def test_without_the_key_nothing_changes(self):
        self.write('discover_paths: []\n')
        self.env(DEPLOY_CODE=VALUE)
        self.assertEqual(redact(f'x {VALUE} y'), f'x {VALUE} y')

    def test_the_names_of_the_environment_stay_masked(self):
        self.write('redact:\n  env: [DEPLOY_CODE]\n')
        self.env(GITHUB_PAT='Aa1' + 'Bb2Cc3Dd4')
        self.assertEqual(redact('x Aa1Bb2Cc3Dd4 y'), 'x [REDACTED] y')

    def test_a_change_of_the_file_is_read(self):
        self.write('redact:\n  env: [DEPLOY_CODE]\n')
        self.env(DEPLOY_CODE=VALUE, SECOND_CODE='Rt5' + 'yUi8Op1z')
        self.assertEqual(redact('Rt5yUi8Op1z'), 'Rt5yUi8Op1z')
        self.write('redact:\n  env: [DEPLOY_CODE, SECOND_CODE]\n')
        self.assertEqual(redact('Rt5yUi8Op1z'), '[REDACTED]')

    def test_a_failed_read_is_not_remembered(self):
        self.write('redact:\n  env: [DEPLOY_CODE]\n')
        self.env(DEPLOY_CODE=VALUE)
        with mock.patch.object(common, 'read_machine_config_yaml', side_effect=PermissionError('locked')):
            self.assertEqual(redact(f'x {VALUE} y'), f'x {VALUE} y')
        self.assertEqual(redact(f'x {VALUE} y'), 'x [REDACTED] y')

    def test_the_file_is_read_once_for_an_unchanged_config(self):
        self.write('redact:\n  env: [DEPLOY_CODE]\n')
        self.env(DEPLOY_CODE=VALUE)
        with mock.patch.object(common, 'read_machine_config_yaml', wraps=common.read_machine_config_yaml) as read:
            for _ in range(5):
                redact(VALUE)
        self.assertEqual(read.call_count, 1)


class FailSafe(Config):
    BAD = {'a number': 'redact: 5\n', 'a list': 'redact: [a]\n', 'env a string': 'redact:\n  env: DEPLOY_CODE\n', 'env a mapping': 'redact:\n  env: {a: b}\n',
           'an empty name': "redact:\n  env: ['']\n", 'a name with =': "redact:\n  env: ['A=B']\n", 'not yaml': 'redact: [\n', 'a list at the top': '- a\n- b\n'}

    def test_a_bad_config_never_raises_and_the_builtin_rules_stay(self):
        for name, text in self.BAD.items():
            with self.subTest(config=name):
                self.write(text)
                self.env(DEPLOY_CODE=VALUE)
                self.assertEqual(redact(PASSWORD_LINE), 'password=[REDACTED]')
                self.assertEqual(redact(f'x {VALUE} y'), f'x {VALUE} y')

    def test_a_missing_file_never_raises(self):
        self.env()
        self.assertEqual(redact(PASSWORD_LINE), 'password=[REDACTED]')

    def test_the_strings_of_a_half_wrong_list_still_mask(self):
        self.write('redact:\n  env: [DEPLOY_CODE, 5]\n')
        self.env(DEPLOY_CODE=VALUE)
        self.assertEqual(redact(f'x {VALUE} y'), 'x [REDACTED] y')

    def test_the_guard_of_the_real_config_is_not_a_traceback(self):
        with mock.patch.dict(os.environ, {'SKILLSYNC_FORBID_REAL_CONFIG': '1'}):
            os.environ.pop('SKILLSYNC_CONFIG', None)
            self.assertEqual(redact(PASSWORD_LINE), 'password=[REDACTED]')


class Validation(unittest.TestCase):
    def test_good(self):
        self.assertEqual(redact_env_names({}), frozenset())
        self.assertEqual(redact_env_names({'redact': None}), frozenset())
        self.assertEqual(redact_env_names({'redact': {}}), frozenset())
        self.assertEqual(redact_env_names({'redact': {'env': None}}), frozenset())
        self.assertEqual(redact_env_names({'redact': {'env': ['A_B', ' c ']}}), frozenset({'a_b', 'c'}))

    def test_wrong_types_are_one_fixed_message(self):
        for bad in (5, 'x', ['x'], {'env': 'x'}, {'env': [1]}, {'env': ['']}, {'env': [' ']}, {'env': ['A=B']}, {'env': ['A\0B']}, {'env': {'a': 1}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as caught:
                redact_env_names({'redact': bad})
            self.assertEqual(str(caught.exception), MESSAGE)

    def test_the_message_never_quotes_the_config(self):
        with self.assertRaises(ValueError) as caught:
            redact_env_names({'redact': {'env': ['SECRET_NAME_IN_CONFIG', 5]}})
        self.assertNotIn('SECRET_NAME_IN_CONFIG', str(caught.exception))


class AtTheEntryOfTheSyncCommands(unittest.TestCase):
    def test_a_wrong_redact_env_stops_discover_manifests_with_the_fixed_message(self):
        from skillsync_workflow import cli
        secret = 'secret' + '-name'
        for value in (secret, {'a': secret}, [secret, 5], [''], ['a=b']):
            with self.subTest(value=value), self.assertRaises(ValueError) as caught:
                cli.discover_manifests({'redact': {'env': value}})
            self.assertEqual(str(caught.exception), MESSAGE)
            self.assertNotIn('secret-name', str(caught.exception))

    def test_a_good_or_missing_key_changes_nothing(self):
        from skillsync_workflow import cli
        self.assertEqual(cli.discover_manifests({'redact': {'env': ['DEPLOY_CODE']}}), [])
        self.assertEqual(cli.discover_manifests({}), [])


class AtTheEntryOfARetroCommand(Config):
    def run_all(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = retro._retro_all(Namespace(run_id=None, path=None, json=True))
        return code, out.getvalue()

    def test_a_wrong_redact_env_blocks_retro_all_with_the_fixed_message(self):
        self.write('redact:\n  env: DEPLOY_CODE\n')
        self.env()
        _code, output = self.run_all()
        report = json.loads(output)
        self.assertEqual((report['status'], report['reason']), ('BLOCKED', MESSAGE))


if __name__ == '__main__':
    unittest.main()
