"""MASK-5 (S2): the scans of `feedback`, `retro` and `prototype` read the one list of token shapes of `secret_words` (K7): they keep every hit they had,
and what the mask knows is found by them too. Every token is composed at run time from fragments (gitleaks)."""
import re
import unittest

from skillsync_workflow import feedback, prototype, retro, secret_words
from skillsync_workflow.secret_words import has_token_shape

BODY = 'A1b2' + 'C3d4' + 'E5f6' + 'G7h8'
LONG = BODY * 3
AWS = 'IOSFODNN7' + 'EXAMPLE'
SHAPES = {
    'github': 'gh' + 'p_' + BODY, 'github-oauth': 'gh' + 'o_' + BODY, 'github-user': 'gh' + 'u_' + BODY, 'github-server': 'gh' + 's_' + BODY,
    'github-refresh': 'gh' + 'r_' + BODY, 'github-fine': 'github' + '_pat_' + BODY, 'gitlab': 'glpat' + '-' + BODY, 'slack': 'xox' + 'b-' + BODY,
    'anthropic': 'sk' + '-ant-' + BODY, 'project': 'sk' + '-proj-' + BODY, 'service': 'sk' + '-svcacct-' + BODY, 'bare': 'sk' + '-' + LONG[:24],
    'stripe': 's' + 'k_live_' + BODY, 'aws': 'AK' + 'IA' + AWS, 'aws-session': 'AS' + 'IA' + AWS, 'google': 'AI' + 'za' + LONG[:32],
    'npm': 'npm' + '_' + LONG[:32], 'jwt': 'ey' + 'J' + 'hbGciOiJI' + '.' + 'eyJzdWIiOiIx' + '.' + 'c2lnbmF0',
    'slack-hook': 'hooks.slack.com/services/' + 'T0000' + '/' + 'B0000' + '/' + BODY,
}
LANGUAGE_CODE = 'sk' + '-SK-ViktoriaNeural'   # a voice name, not a token: the bare `sk-` takes alphanumerics only


def feedback_finds(text):
    return bool(feedback.secret_findings([('t', text)]))


def prototype_finds(text):
    return prototype._has_secret(text)


class OneList(unittest.TestCase):
    def test_every_shape_is_found_by_the_scans_of_feedback_and_prototype(self):
        for name, token in SHAPES.items():
            with self.subTest(shape=name):
                self.assertTrue(has_token_shape(token))
                self.assertTrue(feedback_finds(f'x {token} y'))
                self.assertTrue(prototype_finds(f'x {token} y'))

    def test_the_retro_scan_masks_the_prefixes_of_the_list(self):
        for name in ('github', 'github-oauth', 'github-user', 'github-server', 'github-refresh', 'github-fine', 'gitlab', 'slack', 'anthropic', 'project', 'service',
                     'aws', 'aws-session'):
            with self.subTest(shape=name):
                self.assertEqual(retro._TOKEN.sub('[REDACTED]', f'id {SHAPES[name]} end'), 'id [REDACTED] end')

    def test_the_retro_scan_keeps_its_minimum_of_one_character(self):
        self.assertEqual(retro._TOKEN.sub('[REDACTED]', 'ghp_a'), '[REDACTED]')

    def test_the_prefix_list_and_the_shapes_agree(self):
        prefixes = re.compile(secret_words.TOKEN_PREFIX_PATTERN)
        for name in ('github', 'github-fine', 'gitlab', 'slack', 'anthropic', 'project', 'service'):
            self.assertIsNotNone(prefixes.match(SHAPES[name]), name)

    def test_a_language_code_is_no_token_in_any_scan(self):
        self.assertFalse(has_token_shape(LANGUAGE_CODE))
        self.assertFalse(prototype_finds(f'voice {LANGUAGE_CODE}'))
        self.assertFalse(feedback_finds(f'voice {LANGUAGE_CODE}'))
        self.assertEqual(retro._TOKEN.sub('[REDACTED]', LANGUAGE_CODE), LANGUAGE_CODE)


class Boundaries(unittest.TestCase):
    def test_a_slack_token_with_an_underscore_is_still_a_shape(self):
        token = 'xox' + 'b-' + BODY[:6] + '_' + BODY[6:]
        self.assertTrue(has_token_shape(token))
        self.assertTrue(prototype_finds(f'x {token} y'))

    def test_the_aws_shapes_have_no_boundary_and_retro_takes_both_prefixes(self):
        key = 'AK' + 'IA' + AWS
        self.assertTrue(has_token_shape('Q' + key + 'Z'))
        self.assertEqual(retro._TOKEN.sub('[REDACTED]', 'id ' + 'AS' + 'IA' + AWS + ' end'), 'id [REDACTED] end')

    def test_has_token_shape_itself_finds_what_feedback_finds_through_the_list(self):
        for name, token in SHAPES.items():
            with self.subTest(shape=name):
                self.assertTrue(has_token_shape(f'x {token} y', loose=True))


class NothingIsLost(unittest.TestCase):
    """The hits the scan of the outgoing feedback had without a left boundary and with its own minimum lengths (20 / 15)."""

    def test_a_prefix_inside_a_longer_run_is_still_a_finding_in_feedback(self):
        for text in ('x' + 'gh' + 'p_' + LONG[:22], 'x' + 'github' + '_pat_' + LONG[:22], 'x' + 'glpat' + '-' + LONG[:16]):
            with self.subTest(text=text[:12]):
                self.assertTrue(feedback_finds(text))
                self.assertTrue(has_token_shape(text, loose=True))
                self.assertFalse(has_token_shape(text))

    def test_the_mask_scans_without_the_loose_tier(self):
        self.assertFalse(prototype_finds('x' + 'gh' + 'p_' + LONG[:22]))


if __name__ == '__main__':
    unittest.main()
