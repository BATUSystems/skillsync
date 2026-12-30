"""CORE-2120-RMASK, K10: the detector of the outgoing text (`feedback.secret_findings`) compares with the mask of a FULL pass.

`common.redact_in_full` is `redact` for a string without the window sieve and without the memory of `secrets_scope`: a false "nothing to hide"
there would send a secret. The texts below are found by the comparison with the mask ONLY (every other detector is checked to say no).

Every secret is composed at run time from fragments: no literal that looks like a secret stands in this file (gitleaks). The whole module runs in a
clean environment (`setUpModule`), and no assertion prints a text or a list of secrets: a failure names the case only.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from secret_env import clean_environ  # noqa: E402
from skillsync_workflow import common, feedback, mask_sieve, secret_words  # noqa: E402


def setUpModule():
    unittest.enterModuleContext(clean_environ())


VALUE = 'Hq7' + 'Lm2Zp9' + 'Xw4Rt8Kd'
OTHER = 'Vn3' + 'Bs6Yq1' + 'Ce5Gj0Ta'
ALNUM = 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0'
SHORT = 'Zm9v' + 'OmJh'
ZWSP = '\u200b'
AUTH = 'Author' + 'ization'
BEARER = 'Bea' + 'rer'
PASSWORD = 'pass' + 'word'
MASK = '[REDACTED]'
VARIABLE = 'MY_API_' + 'TOK' + 'EN'
FILLER = 'plain prose of a long document, nothing to hide here\n'


def long(part):
    """`part` on a line of its own in the middle of a text longer than the threshold of the sieve."""
    return FILLER * 60 + part + '\n' + FILLER * 60


# name -> (text, the environment the case needs): found by the comparison with the mask only
ENVIRONMENT_CASES = {
    'environment-secret-without-a-name': (long('the value is ' + VALUE + ' here'), {VARIABLE: VALUE}),
    'environment-secret-split-by-zwsp': (long('the value is ' + VALUE[:6] + ZWSP + VALUE[6:] + ' here'), {VARIABLE: VALUE}),
}
# masked by the stages behind the secrets, so a broken sieve reaches them
SIEVE_CASES = {
    'short-authorization': (long(AUTH + ': Basic ' + SHORT), {}),
    'password-split-by-zwsp': (long(PASSWORD[:4] + ZWSP + PASSWORD[4:] + '=' + VALUE), {}),
}
CASES = {**ENVIRONMENT_CASES, **SIEVE_CASES}
EXPECTED = [{'label': 'body', 'category': 'secret'}]


def other_detectors(text):
    """What every detector of `secret_findings` but the comparison with the mask says."""
    return (any(pattern.search(text) for pattern in feedback._SECRET_PATTERNS), secret_words.has_token_shape(text, loose=True),
            secret_words.has_jwt(text), feedback._has_secret_name(text), feedback._has_pat_name(text), secret_words.has_short_pair(text, 8))


def broken_sieve(text, stages):
    """A sieve that finds nothing."""
    return text


class Clean(unittest.TestCase):
    """The names of the environment come from `os.environ` alone, also on Windows."""

    def setUp(self):
        self.enterContext(mock.patch.object(common, '_windows_environment', lambda: []))

    def found(self, text, case):
        self.assertTrue(feedback.secret_findings([('body', text)]) == EXPECTED, f'no finding: {case}')


class OnlyTheMaskFindsThem(Clean):
    def test_every_other_detector_says_no(self):
        for case, (text, environment) in CASES.items():
            with self.subTest(case), mock.patch.dict(os.environ, environment):
                self.assertTrue(len(text) > mask_sieve.THRESHOLD, case)
                self.assertFalse(any(other_detectors(text)), f'another detector finds it: {case}')

    def test_without_the_comparison_nothing_finds_them(self):
        """The list in `other_detectors` is a copy: a detector added to `secret_findings` later must not take over a case unnoticed."""
        with mock.patch.object(feedback, 'redact_in_full', lambda text: text):
            for case, (text, environment) in CASES.items():
                with self.subTest(case), mock.patch.dict(os.environ, environment):
                    self.assertTrue(feedback.secret_findings([('body', text)]) == [], f'another detector finds it: {case}')

    def test_the_mask_changes_each_of_them(self):
        for case, (text, environment) in CASES.items():
            with self.subTest(case), mock.patch.dict(os.environ, environment):
                self.assertTrue(common.redact(text) != text, f'the mask finds nothing: {case}')

    def test_the_hidden_cases_need_the_path_of_hidden_characters(self):
        for case in ('environment-secret-split-by-zwsp', 'password-split-by-zwsp'):
            text, environment = CASES[case]
            with self.subTest(case), mock.patch.dict(os.environ, environment):
                self.assertTrue(common._mask_stages(text, list(common.masking_secrets()))[0] == text, f'found on the raw text: {case}')

    def test_a_finding(self):
        for case, (text, environment) in CASES.items():
            with self.subTest(case), mock.patch.dict(os.environ, environment):
                self.found(text, case)

    def test_only_the_text_with_the_secret_is_named(self):
        with mock.patch.dict(os.environ, {VARIABLE: VALUE}):
            result = feedback.secret_findings([('title', long('a title')), ('body', ENVIRONMENT_CASES['environment-secret-without-a-name'][0]),
                                               ('tags', 'one\ntwo')])
        self.assertTrue(result == EXPECTED, 'the findings differ')


class TheSieveDoesNotDecide(Clean):
    def test_a_sieve_that_returns_its_input(self):
        with mock.patch.object(mask_sieve, 'sieved', broken_sieve):
            for case, (text, environment) in SIEVE_CASES.items():
                with self.subTest(case), mock.patch.dict(os.environ, environment):
                    self.assertTrue(common.redact(text) == text, f'the broken sieve does not reach redact: {case}')
            for case, (text, environment) in CASES.items():
                with self.subTest(case), mock.patch.dict(os.environ, environment):
                    self.found(text, case)

    def test_a_sieve_that_raises(self):
        with mock.patch.object(mask_sieve, 'sieved', side_effect=RuntimeError('broken sieve')):
            for case, (text, environment) in CASES.items():
                with self.subTest(case), mock.patch.dict(os.environ, environment):
                    with self.assertRaises(RuntimeError, msg=f'the broken sieve does not reach redact: {case}'):
                        common.redact(text)
                    self.found(text, case)


class TheMemoryOfTheScopeDoesNotDecide(Clean):
    def test_a_poisoned_memory(self):
        for case, (text, environment) in SIEVE_CASES.items():
            with self.subTest(case), mock.patch.dict(os.environ, environment), common.secrets_scope():
                with mock.patch.object(mask_sieve, 'sieved', broken_sieve):
                    self.assertTrue(common.redact(text) == text, f'the memory is not poisoned: {case}')
                memory = common._scope_memory(common.masking_secrets())
                self.assertTrue(memory.get(text) == text, f'the memory does not hold the text: {case}')
                self.assertTrue(common.redact(text) == text, f'redact does not read the memory: {case}')
                self.found(text, case)
                self.assertTrue(common.redact_in_full(text) != text, f'the full pass read the memory: {case}')
                self.assertTrue(memory.get(text) == text, f'the full pass wrote into the memory: {case}')

    def test_the_full_pass_writes_nothing_into_the_memory(self):
        for case, (text, environment) in CASES.items():
            with self.subTest(case), mock.patch.dict(os.environ, environment), common.secrets_scope():
                self.found(text, case)
                common.redact_in_full(text)
                self.assertTrue(common._scope_memory(common.masking_secrets()) == {}, f'the memory was written: {case}')


def samples():
    """name -> text: every stage of the mask, hidden characters, texts without a secret."""
    key = '-----BEGIN ' + 'PRIVATE KEY-----\n' + ALNUM + '\n-----END ' + 'PRIVATE KEY-----'
    parts = {
        'environment-secret': 'x ' + VALUE + ' y',
        'environment-secret-split': 'x ' + VALUE[:5] + ZWSP + VALUE[5:] + ' y',
        'url': 'https://bob:' + OTHER + '@host.example.test/x',
        'token-shape': 'gh' + 'p_' + ALNUM,
        'token-shape-behind-csi': '\x1b[0mgh' + 'p_' + ALNUM + '\x1b[0m',
        'private-key': key,
        'authorization-digest': AUTH + ': Digest username="x", response="' + OTHER + '"',
        'authorization': AUTH + ': Basic ' + SHORT,
        'bearer': BEARER + ' ' + OTHER,
        'key-value': PASSWORD + ' = ' + OTHER,
        'short-pairs': 'pw' + 'd="' + OTHER + '"',
        'hidden-key': PASSWORD[:4] + ZWSP + PASSWORD[4:] + '=' + OTHER,
        'hidden-without-a-secret': 'a word' + ZWSP + 'joined, a soft\u00adhyphen',
        'no-secret': 'nothing to hide, a b c',
        'empty': '',
    }
    return {**parts, **{'long-' + name: long(part) for name, part in parts.items()}}


class TheSameTextAsRedact(Clean):
    def compare(self):
        for case, text in samples().items():
            with self.subTest(case):
                self.assertTrue(common.redact_in_full(text) == common.redact(text), f'differs from redact: {case}')

    def test_at_the_default_threshold_and_below_every_text(self):
        for threshold in (mask_sieve.THRESHOLD, -1):
            with self.subTest(threshold=threshold), mock.patch.object(mask_sieve, 'THRESHOLD', threshold), \
                    mock.patch.dict(os.environ, {VARIABLE: VALUE}):
                self.compare()

    def test_the_samples_hold_what_they_say(self):
        clean = ('hidden-without-a-secret', 'no-secret', 'empty')
        with mock.patch.dict(os.environ, {VARIABLE: VALUE}):
            for case, text in samples().items():
                with self.subTest(case):
                    changed = common.redact_in_full(text) != text
                    self.assertTrue(changed is not case.removeprefix('long-').startswith(clean), f'the sample is not what its name says: {case}')

    def test_a_secret_that_holds_a_hidden_character_itself(self):
        with mock.patch.dict(os.environ, {VARIABLE: VALUE[:6] + ZWSP + VALUE[6:]}):
            # the secret is also read without its hidden character, whether the text holds such a character or not
            for case, text in (('as-it-is', VALUE[:6] + ZWSP + VALUE[6:]), ('without-it', VALUE + ' a' + ZWSP + 'b'), ('nothing-hidden', VALUE)):
                with self.subTest(case):
                    masked = common.redact_in_full(long(text))
                    self.assertTrue(masked == common.redact(long(text)) and MASK in masked and VALUE not in masked, f'differs from redact: {case}')
                    self.found(long(text), case)

    def test_a_scope_masks_with_its_own_secrets(self):
        text = ENVIRONMENT_CASES['environment-secret-without-a-name'][0]
        with mock.patch.dict(os.environ, {VARIABLE: VALUE}):
            with common.secrets_scope():
                del os.environ[VARIABLE]
                masked = common.redact_in_full(text)
                self.assertTrue(masked == common.redact(text) and VALUE not in masked, 'the secrets of the scope are not used')
                self.found(text, 'in a scope')
        self.assertTrue(common.redact_in_full(text) == text, 'the secrets of the scope stay behind it')


class NoSecretNoFinding(Clean):
    TEXTS = {'short': 'nothing to hide', 'long': long('nothing to hide'), 'hidden': long('a word' + ZWSP + 'joined, a soft\u00adhyphen'),
             'empty': '', 'the-word-alone': long('the ' + PASSWORD + ' policy and the ' + AUTH + ' header')}

    def test_no_finding(self):
        texts = list(self.TEXTS.items())
        with mock.patch.dict(os.environ, {VARIABLE: VALUE}):
            self.assertTrue(feedback.secret_findings(texts) == [], 'a finding without a secret')
            with common.secrets_scope():
                self.assertTrue(feedback.secret_findings(texts) == [], 'a finding without a secret, in a scope')


if __name__ == '__main__':
    unittest.main()
