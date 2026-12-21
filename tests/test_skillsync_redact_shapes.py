"""MASK-5 (S1): `common.redact` masks tokens by their shape (`secret_words.TOKEN_SHAPES`) and private key blocks, with no name before them.

Every token is composed at run time from fragments: no literal that looks like a secret stands in this file (gitleaks).
"""
import time
import unittest

from skillsync_workflow import secret_words
from skillsync_workflow.common import redact

BODY = 'A1b2' + 'C3d4' + 'E5f6' + 'G7h8'
LONG = BODY * 3
AWS_BODY = 'IOSFODNN7' + 'EXAMPLE'
MASK = '[REDACTED]'
PEM_BEGIN = '-----BEGIN ' + 'RSA PRIVATE ' + 'KEY-----'
PEM_END = '-----END ' + 'RSA PRIVATE ' + 'KEY-----'

TOKENS = {
    'github': 'gh' + 'p_' + BODY, 'github-oauth': 'gh' + 'o_' + BODY, 'github-user': 'gh' + 'u_' + BODY, 'github-server': 'gh' + 's_' + BODY,
    'github-refresh': 'gh' + 'r_' + BODY, 'github-fine': 'github' + '_pat_' + BODY + '_' + BODY, 'gitlab': 'glpat' + '-' + BODY,
    'slack': 'xox' + 'b-' + BODY, 'anthropic': 'sk' + '-ant-' + BODY, 'openai-project': 'sk' + '-proj-' + BODY, 'service': 'sk' + '-svcacct-' + BODY,
    'bare-sk': 'sk' + '-' + LONG[:24], 'stripe-live': 's' + 'k_live_' + BODY, 'stripe-test': 'r' + 'k_test_' + BODY,
    'aws': 'AK' + 'IA' + AWS_BODY, 'aws-session': 'AS' + 'IA' + AWS_BODY, 'google': 'AI' + 'za' + LONG[:32], 'npm': 'npm' + '_' + LONG[:32],
    'jwt': 'ey' + 'J' + 'hbGciOiJI' + '.' + 'eyJzdWIiOiIx' + '.' + 'c2lnbmF0',
    'slack-hook': 'hooks.slack.com/services/' + 'T0000' + '/' + 'B0000' + '/' + BODY,
}


class TokenShapes(unittest.TestCase):
    def test_every_shape_is_masked_without_a_name(self):
        for label, token in TOKENS.items():
            for text in (token, f'log: {token} end', f'a\n{token}\nb', f'"{token}"', f'({token})'):
                with self.subTest(label=label, text=text):
                    masked = redact(text)
                    self.assertNotIn(token, masked)
                    self.assertIn(MASK, masked)

    def test_the_text_around_is_kept(self):
        self.assertEqual(redact(f'before {TOKENS["github"]} after'), f'before {MASK} after')

    def test_a_token_inside_a_longer_word_is_not_a_start(self):
        for label in ('github', 'github-fine', 'gitlab', 'slack', 'anthropic', 'bare-sk', 'stripe-live', 'google', 'npm', 'jwt'):
            token = TOKENS[label]
            with self.subTest(label=label):
                self.assertEqual(redact('x' + token), 'x' + token)

    def test_a_short_or_ordinary_word_is_not_a_token(self):
        for text in ('sk-learn', 'sk-SK-ViktoriaNeural', 'sk-' + 'a' * 19, 'sk-' + 'a' * 10 + '-' + 'b' * 10, 'ghp_short', 'AKIA' + 'B' * 15,
                     'npm_install', 'eyJ' + 'a' * 5 + '.b.c', 'xoxb-1', 'glpat-12', 'the packet ghp is fine', 'SK-' + 'A' * 30):
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)

    def test_a_named_pair_still_masks_its_value(self):
        self.assertEqual(redact('token=' + TOKENS['github']), 'token=' + MASK)
        self.assertEqual(redact('Authorization: Bearer ' + TOKENS['jwt']), 'Authorization: Bearer ' + MASK)

    def test_two_tokens_in_one_text(self):
        masked = redact(f'{TOKENS["github"]} and {TOKENS["aws"]}')
        self.assertEqual(masked, f'{MASK} and {MASK}')

    def test_the_masking_is_idempotent(self):
        text = f'{TOKENS["github"]} {PEM_BEGIN}\nabc\n{PEM_END}'
        once = redact(text)
        self.assertEqual(redact(once), once)

    def test_the_sieves_hold_every_literal_of_a_match(self):
        for label, token in TOKENS.items():
            with self.subTest(label=label):
                hits = [literals for literals, pattern in secret_words.TOKEN_SHAPES if pattern.search(token)]
                self.assertTrue(hits)
                self.assertTrue(all(any(literal in token for literal in literals) for literals in hits))


class PrivateKeyBlock(unittest.TestCase):
    def test_the_whole_block_is_masked(self):
        text = f'before\n{PEM_BEGIN}\nMIIEvQIBADANBgkq\nhkiG9w0BAQEFAASC\n{PEM_END}\nafter'
        self.assertEqual(redact(text), f'before\n{MASK}\nafter')

    def test_a_block_without_an_end_is_masked_to_the_end_of_the_text(self):
        self.assertEqual(redact(f'x {PEM_BEGIN}\nMIIEvQIBADANBgkq\nrest'), f'x {MASK}')

    def test_a_block_without_an_end_stops_at_the_limit(self):
        tail = 'z' * 100
        masked = redact(f'{PEM_BEGIN}\n' + 'M' * secret_words.PRIVATE_KEY_WINDOW + tail)
        self.assertTrue(masked.startswith(MASK))
        self.assertTrue(masked.endswith(tail))

    def test_the_end_line_beyond_the_limit_is_not_reached(self):
        text = f'{PEM_BEGIN}\n' + 'M' * (secret_words.PRIVATE_KEY_WINDOW + 50) + f'\n{PEM_END}\nafter'
        masked = redact(text)   # by the limit of Q4 the part beyond the window stays; the END line is not searched past it
        self.assertTrue(masked.startswith(MASK))
        self.assertIn('after', masked)

    def test_two_blocks(self):
        block = f'{PEM_BEGIN}\nabc\n{PEM_END}'
        self.assertEqual(redact(f'{block}\nmid\n{block}'), f'{MASK}\nmid\n{MASK}')

    def test_a_certificate_is_not_a_private_key(self):
        text = '-----BEGIN ' + 'CERTIFICATE-----\nMIIabc\n-----END ' + 'CERTIFICATE-----'
        self.assertEqual(redact(text), text)


class Speed(unittest.TestCase):
    LIMIT_S = 3.0

    def test_hostile_inputs_stay_linear(self):
        size = 200_000
        prefixes = ('gh' + 'p_', 'sk' + '-', 'ey' + 'J', 'AK' + 'IA', 'npm' + '_', 'xox' + 'b-', '-----BEGIN ', 'github' + '_pat_', 'AI' + 'za')
        for prefix in prefixes:
            for text in (prefix * (size // len(prefix)), ('a' + prefix) * (size // (len(prefix) + 1)), prefix + 'a' * size,
                         (prefix + 'a.') * (size // (len(prefix) + 2))):
                with self.subTest(prefix=prefix, size=len(text)):
                    started = time.perf_counter()
                    redact(text)
                    self.assertLess(time.perf_counter() - started, self.LIMIT_S)

    def test_a_megabyte_without_a_literal_is_cheap(self):
        text = ('A plain Polish sentence about a build that passed. ' * 21_000)[:1_000_000]
        started = time.perf_counter()
        self.assertEqual(redact(text), text)
        self.assertLess(time.perf_counter() - started, self.LIMIT_S)


if __name__ == '__main__':
    unittest.main()
