"""CORE-2111-PEM part 2: the order of the environment secrets in `common._mask_text`. A shorter secret that is a part of a longer one (or two
secrets that overlap in the text) must not leave the rest of the longer one in the open, whatever the order of the list or of the environment.

T16-T21 of the spec. Every secret is composed at run time from pieces: no literal that looks like a secret stands in this file."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from skillsync_workflow import common  # noqa: E402
from skillsync_workflow.common import redact  # noqa: E402

SHORT = 'Qw7' + 'eR4tY9' + 'u1'                 # 11 characters
LONG = SHORT + 'Kk3M' + 'n8Rt'                  # 19 characters, SHORT is its prefix
MIDDLE = 'Ab5C' + 'd6Ef' + SHORT + 'Gh8J'       # SHORT in the middle
END = 'Zx2' + 'Cv5Bn' + SHORT                   # SHORT at the end
SHARED = 'Lp0O'                                 # the 4 characters two secrets share in the text
FIRST = 'Mn6' + 'Bv1Cx' + SHARED                # ends with SHARED
SECOND = SHARED + 'Tg9' + 'Hy3Uj'               # starts with SHARED
NEIGHBOUR = 'Ws4' + 'Ed5Rf'
OTHER = 'Ik8' + 'Ol9Pp'
LINES = 'first-' + 'Yh7Uj6Ik' + '\n' + 'second-' + 'Rf4Tg5Yh' + '\n'
FRAGMENT = 'second-' + 'Rf4T'                   # a part of the second line, 11 characters


def windows(secret):
    """The 8 character pieces of every line of `secret`: none may stay in a masked text."""
    for line in secret.splitlines():
        for start in range(max(1, len(line) - 7)):
            yield line[start:start + 8]


class OrderOfSecrets(unittest.TestCase):
    """`_mask_text` with an explicit list, then `redact` with the same secrets in the environment, in the given order."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='secret-order-')
        self.addCleanup(directory.cleanup)
        self.config = os.path.join(directory.name, 'absent.yaml')   # no `redact.env` of the machine config
        self.addCleanup(setattr, common, '_REDACT_ENV_CACHE', (None, frozenset()))
        common._REDACT_ENV_CACHE = (None, frozenset())

    def environment(self, secrets):
        variables = {'SKILLSYNC_CONFIG': self.config}
        for index, secret in enumerate(secrets):
            variables[f'ORDER_{index}_TOKEN'] = secret
        return mock.patch.dict(os.environ, variables, clear=True)

    def masked(self, text, secrets):
        """Both ways of masking; each must hide every piece of every secret."""
        results = [common._mask_text(text, list(secrets))]
        with self.environment(secrets):
            results.append(redact(text))
        for result in results:
            for secret in secrets:
                for piece in windows(secret):
                    self.assertNotIn(piece, result, f'a piece of a secret stays in {result!r}')
        self.assertEqual(results[0], results[1])
        return results[0]

    def test_t16_a_shorter_prefix_first(self):
        for secrets in ([SHORT, LONG], [LONG, SHORT]):
            with self.subTest(order=[len(secret) for secret in secrets]):
                self.assertEqual(self.masked(f'a {LONG} b', secrets), 'a [REDACTED] b')

    def test_t17_a_shorter_part_in_the_middle_or_at_the_end(self):
        for longer in (MIDDLE, END):
            for secrets in ([SHORT, longer], [longer, SHORT]):
                with self.subTest(longer=len(longer), first=len(secrets[0])):
                    self.assertEqual(self.masked(f'a {longer} b {SHORT} c', secrets), 'a [REDACTED] b [REDACTED] c')

    def test_t18_two_secrets_overlap_in_the_text(self):
        text = f'a {FIRST}{SECOND[len(SHARED):]} b'
        for secrets in ([FIRST, SECOND], [SECOND, FIRST]):
            with self.subTest(first=secrets[0][:3]):
                self.assertEqual(self.masked(text, secrets), 'a [REDACTED] b')

    def test_t19_two_secrets_side_by_side_stay_two_masks(self):
        for secrets in ([NEIGHBOUR, OTHER], [OTHER, NEIGHBOUR]):
            with self.subTest(first=secrets[0][:3]):
                self.assertEqual(self.masked(f'a {NEIGHBOUR}{OTHER} b', secrets), 'a [REDACTED][REDACTED] b')

    def test_t20_a_fragment_of_a_multi_line_secret_with_windows_line_ends(self):
        text = 'a ' + LINES.replace('\n', '\r\n') + ' b'
        with self.environment([FRAGMENT, LINES]):
            secrets = common._environment_secrets()
            self.assertTrue(LINES.replace('\n', '\r\n') in secrets, 'the CRLF variant is listed')   # the variant of the list
            result = redact(text)
        for secret in (FRAGMENT, LINES):
            for piece in windows(secret):
                self.assertNotIn(piece, result)
        self.assertEqual(result, 'a [REDACTED] b')
        self.assertEqual(common._mask_text(text, secrets), result)

    def test_t21_many_occurrences_stay_linear(self):
        unit = f'{LONG} {SHORT} {FIRST}{SECOND[len(SHARED):]} '

        def best(text):
            times = []
            for _ in range(3):
                started = time.perf_counter()
                common._mask_text(text, [SHORT, LONG, FIRST, SECOND])
                times.append(time.perf_counter() - started)
            return min(times)

        small, large = best(unit * 5000), best(unit * 20000)   # four times the text: linear is about 4x, quadratic about 16x
        self.assertLess(large, 3.0)
        self.assertLess(large, 8 * small + 0.05)

    def test_an_empty_secret_is_skipped(self):
        # an empty secret may come from the branch of hidden characters (a secret made only of them); `find('')` would never move on
        self.assertEqual(common._mask_text('abc ' + SHORT, ['', SHORT]), 'abc [REDACTED]')
        self.assertEqual(common._mask_text('abc', ['']), 'abc')

    def test_text_without_any_secret_is_unchanged(self):
        text = 'nothing to hide here, only words'
        self.assertEqual(common._mask_text(text, [SHORT, LONG]), text)


if __name__ == '__main__':
    unittest.main()
