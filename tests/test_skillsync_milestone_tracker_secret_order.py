"""CORE-2111-PEM part 2, m2: `milestone_tracker._clean` replaced the credentials of the drivers one after another (the longest first) before
`redact`. Two credentials that overlap in the text, or a credential that is a part of an environment secret, must not leave the rest of the
other one in the open, whatever their lengths.

Every secret is composed at run time from pieces: no literal that looks like a secret stands in this file."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from skillsync_workflow import common, milestone_tracker as mt  # noqa: E402

SHARED = 'Lp0O'
FIRST = 'Mn6' + 'Bv1Cx' + SHARED + 'Tg9'       # 15 characters, the longer one: replaced first by the old code
SECOND = SHARED + 'Tg9' + 'Hy3Uj7K'             # 14 characters, its first 7 are the last 7 of FIRST
INNER = 'Rf4' + 'Tg5'                           # 6 characters: a credential, too short for an environment secret
OUTER = 'Ws4' + 'Ed5' + INNER + 'Ik8Ol9'        # 18 characters: an environment secret that holds INNER


def windows(secret, size=6):
    for start in range(max(1, len(secret) - size + 1)):
        yield secret[start:start + size]


class TrackerOrderOfSecrets(unittest.TestCase):

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='tracker-secret-order-')
        self.addCleanup(directory.cleanup)
        self.config = os.path.join(directory.name, 'absent.yaml')   # no `redact.env` of the machine config
        self.addCleanup(setattr, common, '_REDACT_ENV_CACHE', (None, frozenset()))
        common._REDACT_ENV_CACHE = (None, frozenset())

    def cleaned(self, text, variables, secrets):
        with mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': self.config, **variables}, clear=True):
            results = [mt._clean(text), mt._clean(text, credentials=mt._credentials())]
        for result in results:
            for secret in secrets:
                for piece in windows(secret):
                    self.assertNotIn(piece, result, f'a piece of a secret stays in {result!r}')
        self.assertEqual(results[0], results[1])
        return results[0]

    def test_two_credentials_that_overlap_in_the_text(self):
        text = f'state {FIRST[:-7]}{SECOND} done'   # FIRST and SECOND share 7 characters in the text
        self.assertIn(FIRST, text)
        result = self.cleaned(text, {'GH_TOKEN': FIRST, 'JIRA_TOKEN': SECOND}, [FIRST, SECOND])
        self.assertEqual(result, 'state [REDACTED] done')

    def test_a_credential_inside_an_environment_secret(self):
        result = self.cleaned(f'error {OUTER} end', {'GH_TOKEN': INNER, 'ORDER_0_TOKEN': OUTER}, [OUTER])
        self.assertEqual(result, 'error [REDACTED] end')

    def test_a_hidden_character_inside_the_longer_secret(self):
        """Review r1 M1: U+FE0F (not dropped by the cleaning of controls) inside the environment secret; the shorter credential in front of
        it must not be masked on its own first and leave the tail."""
        head = OUTER[:9]                               # a credential: the first 9 characters of the environment secret
        result = self.cleaned(f'error {head}\ufe0f{OUTER[9:]} end', {'GH_TOKEN': head, 'ORDER_0_TOKEN': OUTER}, [OUTER])
        self.assertEqual(result, 'error [REDACTED] end')

    def test_credentials_apart_are_masked_as_before(self):
        """Control: credentials that neither overlap nor touch each give a mask of their own."""
        result = self.cleaned(f'a {FIRST} b {SECOND} c', {'GH_TOKEN': FIRST, 'JIRA_TOKEN': SECOND}, [FIRST, SECOND])
        self.assertEqual(result, 'a [REDACTED] b [REDACTED] c')


if __name__ == '__main__':
    unittest.main()
