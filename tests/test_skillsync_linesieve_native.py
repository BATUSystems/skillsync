"""The line sieve with the REAL native wheel (CORE-2900-R1, step S4): the differential tests of the job `differential` in rust-wheel.yml.

Where no wheel is installed the tests are skipped (category needs-native-wheel); the job runs them with `SKILLSYNC_NATIVE=1` and fails on any skip.
The product is reached through `skillsync_workflow.linesieve` only (the one importer of the module). All names the guard catches are SYNTHETIC.
"""
import json
import random
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow import linesieve  # noqa: E402
from skillsync_workflow.security import leakguard  # noqa: E402

NATIVE = linesieve._load()
NEEDS_NATIVE = unittest.skipIf(NATIVE is None, 'skillsync_native is not installed (no wheel on this machine)')
ENV = linesieve.ENV
HOME = '/ho' + 'me'
AT = chr(64)
SEPARATORS = ['\n', '\r', '\r\n', '\v', '\f', '\x1c', '\x1d', '\x1e', '\x85', '\u2028', '\u2029']
LITERALS = ['om-', 'users', AT, '/home/', 'generated ']


def ascii_lower(text):
    return text.translate({c: c + 32 for c in range(ord('A'), ord('Z') + 1)})


def oracle(text, literals):
    """Lines (of `str.splitlines()`) that pass: a literal in the ASCII-lowercased line, or any non-ASCII character."""
    return [n for n, line in enumerate(text.splitlines()) if not line.isascii() or any(lit in ascii_lower(line) for lit in literals)]


def corpus():
    rng = random.Random(11)
    pieces = ['plain', 'Users', 'USERS', 'o' + 'm-spec', 'x' + AT + 'y.org', HOME + '/a', 'Generated ' + 'with', 'zażółć', 'Stra\u00dfe', 'K\u212a', '\u017f', '\ud800',
              'tail', '', ' ', '\t']
    texts = []
    for _ in range(300):
        parts = []
        for _ in range(rng.randint(1, 8)):
            parts.append(rng.choice(pieces))
            parts.append(rng.choice(SEPARATORS))
        texts.append(''.join(parts))
    texts += ['', '\n', '\r\n\r\n', 'a' * 100000 + AT, ('x' * 50 + '\n') * 2000 + 'users', '\u2028'.join(['users'] * 5)]
    return texts


@NEEDS_NATIVE
class WheelTests(unittest.TestCase):
    def test_the_wheel_fits_the_product(self):
        self.assertEqual(NATIVE.ABI_VERSION, linesieve.ABI_VERSION)

    def test_the_required_mode_builds_a_sieve(self):
        self.assertIsNotNone(linesieve.LineSieve.create(LITERALS, {ENV: '1'}))
        self.assertIsNotNone(linesieve.LineSieve.create(LITERALS, {}))
        self.assertIsNone(linesieve.LineSieve.create(LITERALS, {ENV: '0'}))

    def test_the_numbers_are_those_of_splitlines_for_every_separator(self):
        sieve = linesieve.LineSieve.create(LITERALS, {ENV: '1'})
        for text in corpus():
            with self.subTest(text=text[:30]):
                lines = text.splitlines()
                found = sieve.candidates(text, lines)
                try:
                    text.encode('utf-8')
                except UnicodeEncodeError:
                    self.assertIsNone(found, 'a lone surrogate means the full scan')
                    continue
                self.assertEqual(found, oracle(text, LITERALS))

    def test_a_wrong_abi_is_a_fallback_or_an_error(self):
        wrong = mock.Mock(wraps=NATIVE)
        wrong.ABI_VERSION = linesieve.ABI_VERSION + 1
        with mock.patch.object(linesieve, '_load', return_value=wrong):
            self.assertIsNone(linesieve.LineSieve.create(LITERALS, {}))
            with self.assertRaises(linesieve.SieveError):
                linesieve.LineSieve.create(LITERALS, {ENV: '1'})

    def test_a_scan_gives_the_same_report_with_and_without_the_wheel(self):
        prepared = leakguard.prepare(target=None)
        for text in corpus():
            reports = {}
            for mode in ('0', '', '1'):
                with mock.patch.dict('os.environ', {ENV: mode}):
                    reports[mode] = json.dumps(leakguard.scan_texts([('docs/a.md', text)], prepared), sort_keys=True)
            with self.subTest(text=text[:30]):
                self.assertEqual(reports[''], reports['0'])
                self.assertEqual(reports['1'], reports['0'])

    def test_real_hits_are_found_with_the_wheel(self):
        prepared = leakguard.prepare(target=None)
        text = 'plain\nsee ' + HOME + '/alice/x\nplain\nmail someone' + AT + 'example.org\n'
        reports = {}
        for mode in ('0', '1'):
            with mock.patch.dict('os.environ', {ENV: mode}):
                reports[mode] = leakguard.scan_texts([('docs/a.md', text)], prepared)
        self.assertEqual(reports['1'], reports['0'])
        self.assertEqual(reports['1']['status'], 'FAIL')
        self.assertTrue(any(item['location'].startswith('2:') for item in reports['1']['findings']))


if __name__ == '__main__':
    unittest.main()
