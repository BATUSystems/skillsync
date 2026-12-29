"""MASK-GAPS: `Authorization` with a quoted value and a token glued to the character before it.

Every secret is composed at run time from fragments: no literal that looks like a secret stands in this file (gitleaks).
"""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))   # tests/: secret_env
from secret_env import clean_environ  # noqa: E402

from skillsync_workflow import feedback  # noqa: E402
from skillsync_workflow.common import redact  # noqa: E402


def setUpModule():
    """MASK-TESTENV: the module runs without the secrets of the machine (`tests/secret_env.py`)."""
    patcher = clean_environ()
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)

MASK = '[REDACTED]'
VALUE = 'Hq7' + 'Lm2Zp9' + 'Xw4Rt8Kd'
TOKEN = 'gh' + 'p_' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8'
PAT = 'github' + '_pat_' + 'A1b2C3d4E5f6G7h8I9j0K1_' + 'l2M3n4O5p6Q7r8S9t0U1v2W3x4Y5z6A7b8C9d0E1f2G3h4I5j6K7'
LAB = 'glpat' + '-' + 'A1b2C3d4E5f6G7h8I9j0'


class QuotedAuthorization(unittest.TestCase):
    def test_a_quoted_value_is_masked(self):
        for text in ('Authorization: "%s"', "Authorization: '%s'", '{"Authorization": "%s"}', '{"Authorization": "Basic %s"}',
                     '{"authorization":"Digest %s"}', "{'Authorization': 'Basic %s'}", 'Authorization="Basic %s"',
                     '{\\"Authorization\\": \\"Basic %s\\"}', 'Authorization: "Basic %s", other'):
            with self.subTest(text=text):
                masked = redact(text % VALUE)
                self.assertNotIn(VALUE, masked)
                self.assertIn(MASK, masked)

    def test_a_digest_response_is_masked(self):
        masked = redact('Authorization: Digest username="x", response="%s"' % VALUE)
        self.assertNotIn(VALUE, masked)

    def test_a_serialized_digest_header_is_masked(self):
        import json
        text = json.dumps({'Authorization': 'Digest username="x", realm="r", response="%s", opaque="%s"' % (VALUE, VALUE[::-1])})
        masked = redact(text)
        self.assertNotIn(VALUE, masked)
        self.assertNotIn(VALUE[::-1], masked)

    def test_a_digest_header_in_single_quotes_is_masked(self):
        for text in ("Authorization: Digest username='x', realm='r', response='%s', opaque='%s'",
                     "Authorization: Digest username=\"x\", response='%s', nonce=\"%s\"",
                     "{'Authorization': \"Digest username='x', response='%s', cnonce='%s'\"}"):
            with self.subTest(text=text[:40]):
                masked = redact(text % (VALUE, VALUE[::-1]))
                self.assertNotIn(VALUE, masked)
                self.assertNotIn(VALUE[::-1], masked)

    def test_a_digest_value_with_an_escaped_or_unclosed_quote_is_masked(self):
        for text in ('{"Authorization": "Digest username=\\\'x\\\', response=\\\'%s\\\', nonce=\\\'n\\\'"}',
                     "Authorization: Digest username='x', response='%s",
                     'Authorization: Digest response="%s',
                     "Authorization: Digest response='%s end"):
            with self.subTest(text=text[:40]):
                self.assertNotIn(VALUE, redact(text % VALUE))

    def test_the_old_forms_are_masked_as_before(self):
        for text in ('Authorization: Bearer %s', 'Authorization: %s', '{"Authorization": "Bearer %s"}', 'authorization=basic %s'):
            with self.subTest(text=text):
                self.assertNotIn(VALUE, redact(text % VALUE))

    def test_the_text_around_is_kept(self):
        self.assertEqual(redact('a {"Authorization": "Basic %s"} z' % VALUE), 'a {"Authorization": "Basic %s"} z' % MASK)
        self.assertEqual(redact('Authorization: "%s" next' % VALUE), 'Authorization: "%s" next' % MASK)

    def test_a_text_without_a_value_is_unchanged(self):
        for text in ('Authorization header is required', 'the "Authorization" key', '{"Authorization": ""}', 'Authorization: ', 'authorizations: none'):
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)


class ASecretOfTheEnvironmentWithAHiddenCharacter(unittest.TestCase):
    """A secret pasted with a zero width space (or another hidden character) in its value is masked also where the text has it without one."""
    SECRET = 'Ab1' + '\u200b' + 'Cd2Ef3Gh4'
    PLAIN = 'Ab1' + 'Cd2Ef3Gh4'

    def test_the_plain_form_is_masked(self):
        with mock.patch.dict(os.environ, {'GITHUB_TOKEN': self.SECRET}):
            self.assertEqual(redact(f'a {self.PLAIN} b'), 'a [REDACTED] b')
            self.assertEqual(redact(f'a {self.SECRET} b'), 'a [REDACTED] b')

    def test_the_feedback_scan_finds_it(self):
        with mock.patch.dict(os.environ, {'GITHUB_TOKEN': self.SECRET}):
            self.assertEqual(len(feedback.secret_findings([('body', f'see {self.PLAIN} here')])), 1)

    def test_a_multi_line_secret_is_masked_also_with_windows_line_ends(self):
        secret = 'line-one-Ab1' + '\u200b' + 'Cd2\nline-two-Ef3Gh4'
        plain = 'line-one-Ab1Cd2\r\nline-two-Ef3Gh4'
        with mock.patch.dict(os.environ, {'GITHUB_TOKEN': secret}):
            self.assertEqual(redact(f'a {plain} b'), 'a [REDACTED] b')

    def test_a_plain_form_shorter_than_the_minimum_is_not_looked_for(self):
        short = 'Ab1' + '\u200b' * 6 + 'Cd'   # 11 characters with the hidden ones, 5 without
        with mock.patch.dict(os.environ, {'GITHUB_TOKEN': short}):
            self.assertEqual(redact('a Ab1Cd b'), 'a Ab1Cd b')
            self.assertEqual(redact(f'a {short} b'), 'a [REDACTED] b')


class GluedTokens(unittest.TestCase):
    def test_a_token_glued_to_a_letter_or_a_digit_is_masked(self):
        for before in ('x', 'x3', '7', 'A', 'n'):
            for token in (TOKEN, PAT, LAB):
                with self.subTest(before=before, token=token[:6]):
                    masked = redact('see ' + before + token + ' end')
                    self.assertNotIn(token[6:], masked)
                    self.assertIn(MASK, masked)

    def test_a_token_after_a_literal_escape_is_masked(self):
        for escape in ('\\033', '\\e', '\\033[0m\\033', '\\x1b', '\\u001b', '\\0', '\\a'):
            for token in (TOKEN, PAT, LAB):
                with self.subTest(escape=escape, token=token[:6]):
                    masked = redact('log:' + escape + token + ' end')
                    self.assertNotIn(token[6:], masked)

    def test_a_literal_escape_opens_the_boundary_for_a_short_body_too(self):
        short = 'gh' + 'p_' + 'A1b2C3d4E5f6G7h8'
        for escape in ('\\033', '\\e', '\\a', '\\012', '\\177'):
            with self.subTest(escape=escape):
                self.assertEqual(redact('log:' + escape + short + ' end'), 'log:' + escape + MASK + ' end')
        self.assertEqual(redact('x' + short), 'x' + short)

    def test_the_known_boundaries_still_hold(self):
        for before in (' ', '_', '=', '\x1b', '"'):
            self.assertEqual(redact('x' + before + TOKEN), 'x' + before + MASK)

    def test_a_short_body_glued_to_a_word_is_plain_text(self):
        for text in ('xgh' + 'p_' + 'A1b2C3d4E5f6G7h8', 'xglpat' + '-short', 'ver3gh' + 'o_' + 'A1b2C3d4'):
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)

    def test_ordinary_text_around_the_prefixes_stays_plain(self):
        sha = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'
        base64 = 'QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVowMTIzNDU2Nzg5YWJjZGVmZ2hpamtsbW5vcHFy'
        for text in (sha, base64, f'sha256:{sha} {base64}', f'https://example.org/{sha}/{base64}?a=1', f'/srv/app/docs/{sha}.md',
                     'docs/notes-on-gh' + 'p_.md', 'see gh' + 'p_ in the docs and xox' + 'b- too',
                     'the gh' + 'p_' + ' prefix', 'a-glpat' + '-', 'aws ' + 'AKIA' + ' key', 'neighp_x', 'hash' + 'ghp' + '_' + 'ab', 'x' * 400,
                     'ghp ' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8'):
            with self.subTest(text=text[:60]):
                self.assertEqual(redact(text), text)

    def test_a_glued_prefix_is_not_a_second_start(self):
        self.assertEqual(redact('gh' + 'p_' + TOKEN), MASK)

    def test_linear_on_a_hostile_text(self):
        for text in ('Authorization: Digest ' + 'a=a' * 50000, 'Authorization: Digest ' + 'a=\"' * 30000, 'Authorization' * 20000 + ': ', 'Authorization: "' * 30000):
            started = time.perf_counter()
            redact(text)
            self.assertLess(time.perf_counter() - started, 3.0)
        for text in (('gh' + 'p_') * 20000, 'gh' + 'p_' + 'A' * 200000 + '!', ('x3gh' + 'p_' + 'A1') * 20000, 'github' + '_pat_' * 30000):
            started = time.perf_counter()
            redact(text)
            self.assertLess(time.perf_counter() - started, 3.0)


if __name__ == '__main__':
    unittest.main()
