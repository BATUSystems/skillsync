"""MASK-5 (S1): `common.redact` masks tokens by their shape (`secret_words.TOKEN_SHAPES`) and private key blocks, with no name before them.

Every token is composed at run time from fragments: no literal that looks like a secret stands in this file (gitleaks).
"""
import time
import unittest
from unittest import mock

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


class Boundaries(unittest.TestCase):
    def test_a_token_after_an_escape_of_serialized_text_is_masked(self):
        token = TOKENS['github']
        for prefix in ('\\n', '\\t', '\\r', '%20', '%0A', '\x1b[32m', '\x1b[0m', '\x1b[1;32m', '\\u0027', '\\x27'):
            for label in ('github', 'gitlab', 'anthropic', 'bare-sk', 'google', 'npm', 'jwt', 'slack'):
                with self.subTest(prefix=prefix, label=label):
                    self.assertEqual(redact('a' + prefix + TOKENS[label]), 'a' + prefix + MASK)

    def test_a_token_after_a_separator(self):
        for separator in ('_', '=', '/', ':', ' ', '"', '\n', '>', '(', '.'):
            with self.subTest(separator=repr(separator)):
                self.assertEqual(redact('x' + separator + TOKENS['github']), 'x' + separator + MASK)

    def test_a_letter_or_a_digit_before_the_prefix_is_no_boundary(self):
        for before in ('x', '7', 'n', 't', 'A'):
            with self.subTest(before=before):
                self.assertEqual(redact(before + TOKENS['github']), before + TOKENS['github'])

    def test_a_token_longer_than_the_minimum_is_masked_whole(self):
        self.assertEqual(redact('see gh' + 'p_' + LONG + ' end'), 'see ' + MASK + ' end')

    def test_a_format_character_inside_the_token(self):
        token = TOKENS['github']
        self.assertEqual(redact(token[:8] + '\u200b' + token[8:]), MASK)

    def test_a_token_inside_a_private_key_block(self):
        self.assertEqual(redact(f'{TOKENS["github"]} {PEM_BEGIN}\n{TOKENS["npm"]}\n{PEM_END}'), f'{MASK} {MASK}')


class ColourSequences(unittest.TestCase):
    def test_a_token_after_a_colour_sequence_is_masked(self):
        token = TOKENS['github']
        for sequence in ('\x1b[01;31m\x1b[K', '\x1b[38;5;208m', '\x1b[K', '\x1b[1;4;32m', '\x1b[0m', '\x1b[?25h', '\x1b[2J',
                         '\\u001b[38;5;208m', '\\x1b[01;31m', '\\u001B[K'):
            for label in ('github', 'anthropic', 'jwt', 'npm', 'bare-sk'):
                with self.subTest(sequence=sequence, label=label):
                    self.assertEqual(redact('match: ' + sequence + TOKENS[label] + sequence + ' end'), 'match: ' + sequence + MASK + sequence + ' end')

    def test_the_text_without_a_token_comes_back_unchanged(self):
        text = '\x1b[01;31m\x1b[Kerror\x1b[m\x1b[K: plain \x1b[38;5;208m text'
        self.assertEqual(redact(text), text)

    def test_a_letter_before_the_sequence_does_not_open_a_boundary_for_a_token_in_a_word(self):
        self.assertEqual(redact('x' + TOKENS['github']), 'x' + TOKENS['github'])
        self.assertEqual(redact('\x1b[1mx' + TOKENS['github']), '\x1b[1mx' + TOKENS['github'])

    def test_a_separator_character_already_in_the_text_is_kept(self):
        text = '\ue000 \x1b[32m' + TOKENS['github'] + ' \ue001 \ue002'
        self.assertEqual(redact(text), '\ue000 \x1b[32m' + MASK + ' \ue001 \ue002')

    def test_a_text_that_uses_the_first_separators_is_masked_too(self):
        text = '\ue000\ue001\ue002\x1b[32m' + TOKENS['github']
        self.assertEqual(redact(text), '\ue000\ue001\ue002\x1b[32m' + MASK)

    def test_an_incomplete_sequence_does_not_hide_the_token(self):
        for opener in ('\x1b[', '\x1b[1;', '\x1b[?', '\x1b[01;31:', '\\u001b['):
            for label in ('github', 'aws', 'npm', 'anthropic', 'jwt', 'google'):
                with self.subTest(opener=opener, label=label):
                    self.assertEqual(redact(opener + TOKENS[label]), opener + MASK)

    def test_the_wider_grammar_of_a_sequence(self):
        for sequence in ('\x1b[>4;2m', '\x1b[=1u', '\x1b[<u', '\x1b[2 q', '\\033[01;31m', '\\e[0m', '\\x1B[K'):
            with self.subTest(sequence=sequence):
                self.assertEqual(redact(sequence + TOKENS['github']), sequence + MASK)

    def test_a_token_a_sequence_and_a_token(self):
        text = TOKENS['github'] + '\x1b[0m' + TOKENS['npm']
        self.assertEqual(redact(text), MASK + '\x1b[0m' + MASK)

    def test_the_final_letter_of_a_sequence_may_be_the_first_letter_of_the_token(self):
        self.assertEqual(redact('\x1b[1m' + 'sk-' + 'a' * 22), '\x1b[1m' + MASK)

    def test_every_separator_of_the_first_range_taken(self):
        text = ''.join(map(chr, range(0xE000, 0xF900))) + '\x1b[32m' + TOKENS['github']
        self.assertTrue(redact(text).endswith('\x1b[32m' + MASK))

    def test_many_sequences_stay_linear(self):
        started = time.perf_counter()
        redact('\x1b[1;31m' * 40_000 + 'gh' + 'p_' + 'a' * 50_000)
        redact('\x1b[1m' * 80_000)
        redact('\x1b[' + '1;' * 80_000)
        redact('\x1b[' + '1;' * 40_000 + 'gh' + 'p_' + 'a' * 50_000)
        self.assertLess(time.perf_counter() - started, 4.0)


class PrivateKeyBlock(unittest.TestCase):
    def test_a_pgp_key_block(self):
        begin, end = '-----BEGIN ' + 'PGP PRIVATE ' + 'KEY BLOCK-----', '-----END ' + 'PGP PRIVATE ' + 'KEY BLOCK-----'
        self.assertEqual(redact(f'a\n{begin}\nxyz\n{end}\nb'), f'a\n{MASK}\nb')

    def test_an_end_line_alone_is_left(self):
        self.assertEqual(redact(PEM_END), PEM_END)

    def test_the_whole_block_is_masked(self):
        text = f'before\n{PEM_BEGIN}\nMIIEvQIBADANBgkq\nhkiG9w0BAQEFAASC\n{PEM_END}\nafter'
        self.assertEqual(redact(text), f'before\n{MASK}\nafter')

    def test_a_block_without_an_end_is_masked_to_the_end_of_the_text(self):
        self.assertEqual(redact(f'x {PEM_BEGIN}\nMIIEvQIBADANBgkq\nrest'), f'x {MASK}')

    def test_a_large_key_is_masked_whole(self):
        body = '\n'.join('M' * 64 for _ in range(190))   # about 12 KiB of base64, the size of an RSA 16384 key
        self.assertEqual(redact(f'a\n{PEM_BEGIN}\n{body}\n{PEM_END}\nb'), f'a\n{MASK}\nb')

    def test_a_block_without_an_end_stops_at_the_limit(self):
        header = f'{PEM_BEGIN}\n'
        masked = redact(header + 'M' * (secret_words.PRIVATE_KEY_WINDOW * 2) + 'z' * 100)
        self.assertEqual(masked, MASK + 'M' * (secret_words.PRIVATE_KEY_WINDOW + len(header)) + 'z' * 100)   # the window counts from the header

    def test_the_end_line_beyond_the_limit_is_not_reached(self):
        text = f'{PEM_BEGIN}\n' + 'M' * (secret_words.PRIVATE_KEY_WINDOW + 50) + f'\n{PEM_END}\nafter'
        left = 50 + len(f'{PEM_BEGIN}\n')   # the window counts from the header, so that many characters of the body are past it
        self.assertEqual(redact(text), MASK + 'M' * left + f'\n{PEM_END}\nafter')

    def test_two_blocks(self):
        block = f'{PEM_BEGIN}\nabc\n{PEM_END}'
        self.assertEqual(redact(f'{block}\nmid\n{block}'), f'{MASK}\nmid\n{MASK}')

    def test_a_certificate_is_not_a_private_key(self):
        text = '-----BEGIN ' + 'CERTIFICATE-----\nMIIabc\n-----END ' + 'CERTIFICATE-----'
        self.assertEqual(redact(text), text)



class PrivateKeyBlockBoundaries(unittest.TestCase):
    """CORE-2111-PEM: a block that is cut off (an END line without its dashes, no END line at all) ends at the latest where the header of the next
    private key block starts, so that block is masked from its own header and none of its body is left in the open; any other BEGIN line cuts
    nothing (T1-T14 of the spec)."""
    BODIES = ('MIIE' + 'owIBAAKCAQEA' + 'q' * 40, 'MIIC' + 'eAIBADANBgkq' + 'z' * 40, 'MIIB' + 'VQIBADANBgkq' + 'w' * 40)
    EC_BEGIN = '-----BEGIN ' + 'EC PRIVATE ' + 'KEY-----'
    EC_END = '-----END ' + 'EC PRIVATE ' + 'KEY-----'
    CUT_END = PEM_END[:-5]   # the END line without its closing dashes

    def assert_hidden(self, text, expected=None):
        for name, mask in (('redact', redact), ('mask_token_shapes', secret_words.mask_token_shapes)):
            with self.subTest(function=name):
                out = mask(text)
                for body in self.BODIES:
                    for start in range(0, len(body) - 7):   # no piece of a body, not only the whole of it
                        self.assertNotIn(body[start:start + 8], out)
                if expected is not None:
                    self.assertEqual(out, expected)

    def test_t1_a_cut_end_line_then_the_next_block(self):
        a, b, _ = self.BODIES
        self.assert_hidden(f'{PEM_BEGIN}\n{a}\n{self.CUT_END}\n{PEM_BEGIN}\n{b}\n{PEM_END}\n', f'{MASK}{MASK}\n')

    def test_t2_a_cut_end_line_text_then_a_block_of_another_type(self):
        a, b, _ = self.BODIES
        self.assert_hidden(f'{PEM_BEGIN}\n{a}\n{self.CUT_END}\ntext\n{self.EC_BEGIN}\n{b}\n{self.EC_END}\nafter', f'{MASK}{MASK}\nafter')

    def test_t3_three_blocks_the_middle_one_cut(self):
        a, b, c = self.BODIES
        self.assert_hidden(f'{PEM_BEGIN}\n{a}\n{PEM_END}\n{self.EC_BEGIN}\n{b}\n{self.EC_END[:-5]}\n{PEM_BEGIN}\n{c}\n{PEM_END}', f'{MASK}\n{MASK}{MASK}')

    def test_t4_an_end_line_with_four_dashes_then_the_next_block(self):
        a, b, _ = self.BODIES
        self.assert_hidden(f'{PEM_BEGIN}\n{a}\n{PEM_END[:-1]}\n{PEM_BEGIN}\n{b}\n{PEM_END}', f'{MASK}{MASK}')

    def test_t5_no_end_line_and_the_next_block_across_the_limit(self):
        a, b, _ = self.BODIES
        first = f'{PEM_BEGIN}\n{a}\n'
        for gap in (200, 120, 60, 11, 10, 9, 5, 2, 1, -20):   # the next header that many characters before the limit of the first block (-20: after it)
            with self.subTest(gap=gap):
                filler = 'x' * (secret_words.PRIVATE_KEY_WINDOW - len(first) - gap - 1) + '\n'
                tail = 'y' * 400
                text = f'{first}{filler}{PEM_BEGIN}\n{b}{tail}\n{PEM_END}\nafter'
                self.assert_hidden(text)
                for mask in (redact, secret_words.mask_token_shapes):
                    self.assertNotIn('y' * 8, mask(text))   # the body of the next block past the limit of the first one
                    self.assertTrue(mask(text).endswith('\nafter'))

    def test_t5b_a_cut_end_line_and_the_next_header_across_the_limit(self):
        a, b, _ = self.BODIES
        first = f'{PEM_BEGIN}\n{a}\n{self.CUT_END}\n'
        for gap in (10, 5, 1):
            with self.subTest(gap=gap):
                filler = 'x' * (secret_words.PRIVATE_KEY_WINDOW - len(first) - gap - 1) + '\n'
                self.assert_hidden(f'{first}{filler}{PEM_BEGIN}\n{b}\n{PEM_END}\nafter')

    def test_t6_no_end_line_and_the_next_block_inside_the_window(self):
        a, b, _ = self.BODIES
        self.assert_hidden(f'{PEM_BEGIN}\n{a}\n{PEM_BEGIN}\n{b}\n{PEM_END}\nafter')

    def test_t7_one_block_without_an_end_line_to_the_end_of_the_text(self):
        a, _, _ = self.BODIES
        self.assert_hidden(f'x {PEM_BEGIN}\n{a}\nrest', f'x {MASK}')

    def test_t8_two_whole_blocks_one_after_the_other(self):
        a, b, _ = self.BODIES
        self.assert_hidden(f'{PEM_BEGIN}\n{a}\n{PEM_END}{PEM_BEGIN}\n{b}\n{PEM_END}', f'{MASK}{MASK}')

    def test_t9_a_cut_end_line_at_the_end_of_the_text(self):
        a, _, _ = self.BODIES
        self.assert_hidden(f'x\n{PEM_BEGIN}\n{a}\n{self.CUT_END}', f'x\n{MASK}')

    def test_t11_a_certificate_header_inside_a_key_block_does_not_cut_it(self):
        a, b, _ = self.BODIES
        cert = '-----BEGIN ' + 'CERTIFICATE-----'
        self.assert_hidden(f'x\n{PEM_BEGIN}\n{a}\n{cert}\n{b}\n{PEM_END}\ny', f'x\n{MASK}\ny')

    def test_t12_a_bare_begin_inside_a_key_block_does_not_cut_it(self):
        a, b, _ = self.BODIES
        self.assert_hidden(f'{PEM_BEGIN}\nComment: -----BEGIN\n{a}\n-----BEGIN foo\n{b}\n{PEM_END}', MASK)

    def test_t13_no_end_line_then_a_broken_header_stays_inside_the_first_block(self):
        a, b, _ = self.BODIES
        broken = '-----BEGIN ' + 'RSA PRIVATE ' + 'KEY----'
        self.assert_hidden(f'{PEM_BEGIN}\n{a}\n{broken}\n{b}\n', MASK)

    def test_t14_key_certificate_key(self):
        a, _, c = self.BODIES
        cert = '-----BEGIN ' + 'CERTIFICATE-----\nMIIcert\n-----END ' + 'CERTIFICATE-----'
        self.assert_hidden(f'{PEM_BEGIN}\n{a}\n{PEM_END}\n{cert}\n{PEM_BEGIN}\n{c}\n{PEM_END}', f'{MASK}\n{cert}\n{MASK}')
        # a cut END line ends at the dashes of the certificate header, which is no secret and may stay partly in the open
        self.assert_hidden(f'{PEM_BEGIN}\n{a}\n{self.CUT_END}\n{cert}\n{PEM_BEGIN}\n{c}\n{PEM_END}')

    def test_t15_the_searches_stay_linear_with_many_headers_without_an_end(self):
        # every block ends at the next private key header, so the `find` calls cover parts that do not overlap (without the cut each header
        # would search its whole 64 KiB window: headers x window instead of the length of the text)
        class Counted(str):
            scanned = 0

            def find(self, sub, start=0, end=None):
                stop = len(self) if end is None else min(end, len(self))
                Counted.scanned += max(0, stop - start)
                return str.find(self, sub, start, end)

        text = Counted(''.join(f'{PEM_BEGIN}\n{self.BODIES[0]}\n' for _ in range(2000)))
        out = secret_words.mask_private_key_blocks(text)
        self.assertEqual(out, MASK * 2000)
        self.assertLess(Counted.scanned, 3 * len(text))

    def test_t10_a_header_with_four_dashes_is_no_header(self):
        # a known limit (spec, „Znane ograniczenie”): without a header the body is not masked as a block
        text = '-----BEGIN ' + 'RSA PRIVATE ' + 'KEY----\n' + self.BODIES[0] + '\n'
        self.assertEqual(secret_words.mask_private_key_blocks(text), text)

class Sieves(unittest.TestCase):
    class Spy:
        def __init__(self, pattern):
            self.pattern, self.calls = pattern, 0

        def sub(self, *args):
            self.calls += 1
            return self.pattern.sub(*args)

    def run_with_spies(self, text):
        spies = [(literals, self.Spy(pattern)) for literals, pattern in secret_words.TOKEN_SHAPES]
        with mock.patch.object(secret_words, 'TOKEN_SHAPES', tuple(spies)):
            result = redact(text)
        return result, [spy.calls for _, spy in spies]

    def test_no_pattern_runs_on_a_text_without_its_literal(self):
        _, calls = self.run_with_spies('A plain sentence about a passed build, without any token.')
        self.assertEqual(calls, [0] * len(calls))

    def test_only_the_patterns_of_a_present_literal_run(self):
        for label, token in TOKENS.items():
            with self.subTest(label=label):
                _, calls = self.run_with_spies('x ' + token)
                ran = [index for index, count in enumerate(calls) if count]
                self.assertTrue(ran)
                self.assertTrue(all(any(literal in token for literal in secret_words.TOKEN_SHAPES[index][0]) for index in ran))

    def test_every_literal_alone_opens_its_pattern(self):
        for literals, pattern in secret_words.TOKEN_SHAPES:
            for literal in literals:
                with self.subTest(literal=literal):
                    _, calls = self.run_with_spies('x ' + literal)
                    self.assertGreaterEqual(sum(calls), 1)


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
