"""CORE-2111-PEM part 2, m1: `common._redact_html` masks the text nodes one by one before it looks at the visible text of a block. A shorter
secret that fills one node must not hide a longer secret (or an overlapping one) that runs on into the next node: the visible text of the block
must hold no piece of any secret, whatever the order of the secrets.

Every secret is composed at run time from pieces: no literal that looks like a secret stands in this file."""
import html
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from skillsync_workflow import common  # noqa: E402
from skillsync_workflow.common import redact, visible_html_text  # noqa: E402

SHORT = 'Qw7' + 'eR4tY9' + 'u1'                 # 11 characters
TAIL = 'Kk3M' + 'n8Rt'
LONG = SHORT + TAIL                             # 19 characters, SHORT is its prefix
SHARED = 'Lp0O'
FIRST = 'Mn6' + 'Bv1Cx' + SHARED                # ends with SHARED
SECOND = SHARED + 'Tg9' + 'Hy3Uj'               # starts with SHARED
NEIGHBOUR = 'Ws4' + 'Ed5Rf'
OTHER = 'Ik8' + 'Ol9Pp'


def windows(secret):
    """The 8 character pieces of `secret`: none may stay in a masked text."""
    for start in range(max(1, len(secret) - 7)):
        yield secret[start:start + 8]


class HtmlOrderOfSecrets(unittest.TestCase):

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='html-secret-order-')
        self.addCleanup(directory.cleanup)
        self.config = os.path.join(directory.name, 'absent.yaml')   # no `redact.env` of the machine config
        self.addCleanup(setattr, common, '_REDACT_ENV_CACHE', (None, frozenset()))
        common._REDACT_ENV_CACHE = (None, frozenset())

    def masked(self, rendered, secrets):
        """The field `html` masked with an explicit list and through `redact` with the secrets in the environment; neither the markup nor the
        visible text may hold a piece of a secret."""
        results = [common._redact({'html': rendered}, list(secrets))['html']]
        variables = {'SKILLSYNC_CONFIG': self.config, **{f'HTML_{index}_TOKEN': secret for index, secret in enumerate(secrets)}}
        with mock.patch.dict(os.environ, variables, clear=True):
            results.append(redact({'html': rendered})['html'])
        for result in results:
            for text in (result, html.unescape(result), visible_html_text(result)):
                for secret in secrets:
                    for piece in windows(secret):
                        self.assertNotIn(piece, text, f'a piece of a secret stays in {result!r}')
        self.assertEqual(results[0], results[1])
        return results[0]

    def test_a_shorter_secret_in_one_node_does_not_open_the_longer_one(self):
        for secrets in ([SHORT, LONG], [LONG, SHORT]):
            with self.subTest(order=[len(secret) for secret in secrets]):
                result = self.masked(f'<p><code>{SHORT}</code>{TAIL}</p>', secrets)
                self.assertEqual(result, '<p><code>[REDACTED]</code></p>')   # masked where it starts, the markup stays

    def test_two_secrets_overlapping_across_nodes(self):
        for secrets in ([FIRST, SECOND], [SECOND, FIRST]):
            with self.subTest(first=secrets[0] == FIRST):
                result = self.masked(f'<p>a <b>{FIRST}</b>{SECOND[len(SHARED):]} b</p>', secrets)
                self.assertEqual(result, '<p>a <b>[REDACTED]</b> b</p>')   # masked where it starts, the markup stays

    def test_one_part_ends_a_secret_and_starts_the_next(self):
        head, tail = NEIGHBOUR[:4], NEIGHBOUR[4:]
        start, rest = OTHER[:3], OTHER[3:]
        result = self.masked(f'<li>x {head}<em>{tail} y {start}</em>{rest} z</li>', [NEIGHBOUR, OTHER])
        self.assertEqual(result, '<li>x [REDACTED]<em> y [REDACTED]</em> z</li>')

    def test_a_block_tag_ends_the_joined_text(self):
        """Control: a block tag ends a line of the visible text, so a secret is not looked for across it (the reader sees two lines): the
        same as the plain text of those two lines, which keeps the second line too."""
        secrets = [SHORT, LONG]
        self.assertEqual(common._mask_text(f'{SHORT}\n{TAIL} b', secrets), f'[REDACTED]\n{TAIL} b')
        self.assertEqual(common._redact({'html': f'<p>{SHORT}</p><p>{TAIL} b</p>'}, secrets)['html'], f'<p>[REDACTED]</p><p>{TAIL} b</p>')

    def test_a_secret_inside_one_node_keeps_the_markup(self):
        """Control: when masking the nodes one by one already hides everything the visible text holds, the markup stays."""
        result = self.masked(f'<p id="x"><code>{LONG}</code> tail</p>', [SHORT, LONG])
        self.assertEqual(result, '<p id="x"><code>[REDACTED]</code> tail</p>')


if __name__ == '__main__':
    unittest.main()
