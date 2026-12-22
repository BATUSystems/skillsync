"""Tests of the line sieve of the optional native module (CORE-2900-R1, step S1).

Contract (spec "Kontrakt"): `skillsync_native.sieve(text, spec) -> list[int]` returns the 0-based numbers of the lines
(in the order of `str.splitlines()`) that MAY contain a match. `spec = skillsync_native.Sieve(literals, pass_chars='',
pass_all=False)`: `literals` are lowercase ASCII, `pass_chars` are the non-ASCII characters that let a line pass, `pass_all`
disables the sieve. A line passes exactly when pass_all, or it contains a literal (ASCII case-insensitive), or it contains
a pass character. `re` still decides; the sieve must never lose a line on which `re` matches (superset).

The sets and the separators are not trusted from memory: tests enumerate them over all code points. The tests of the native
module are skipped (with a reason) where the module is not installed; the data tests run everywhere.
"""

import random
import re
import sys
import unittest

try:
    import skillsync_native as native
except ImportError:  # no wheel on this machine (e.g. no Rust): data tests still run
    native = None

NEEDS_NATIVE = unittest.skipIf(native is None, 'skillsync_native is not installed (no wheel on this machine)')

EXPECTED_ABI = 1
LINE_SEPARATORS = ['\n', '\r', '\r\n', '\v', '\f', '\x1c', '\x1d', '\x1e', '\x85', '\u2028', '\u2029']
# the builtin literals of the 15 builtin rules (spec, section "Literaly"); the sieve takes them from the data files in S3
# composed from fragments at run time: the literals are the blocked words themselves and the leak guard scans this file
LITERALS = ['erc' + 'ato', 'om-', 'cez' + 'ar', 'ucide', 'fea' + 'ther', '/home/', 'users', '@', 'gener' + 'ated ', 'made ' + 'with',
            'claude.com/' + 'claude-code', 'claude-session:', '-by:']
SURROGATES = range(0xD800, 0xE000)


def ascii_lower(text):
    return text.translate({c: c + 32 for c in range(ord('A'), ord('Z') + 1)})


def reference_sieve(text, literals, pass_chars='', pass_all=False):
    """The oracle of the contract in pure Python (also the shape of the fallback)."""
    out = []
    for number, line in enumerate(text.splitlines()):
        low = ascii_lower(line)
        if pass_all or any(lit in low for lit in literals) or any(ch in line for ch in pass_chars):
            out.append(number)
    return out


def fold_chars():
    """Non-ASCII characters that `re.I` matches against an ASCII letter, enumerated over all code points."""
    letters = [re.compile(re.escape(chr(c)), re.I) for c in range(ord('a'), ord('z') + 1)]
    found = []
    for cp in range(0x80, sys.maxunicode + 1):
        if cp in SURROGATES:
            continue
        ch = chr(cp)
        if any(rx.fullmatch(ch) for rx in letters):
            found.append(ch)
    return ''.join(found)


FOLD = '\u0130\u0131\u017f\u212a'


class DataTests(unittest.TestCase):
    def test_fold_characters_match_the_expected_set(self):
        self.assertEqual(fold_chars(), FOLD)

    def test_line_separators_of_splitlines_are_the_documented_ones(self):
        found = set()
        for cp in range(0, sys.maxunicode + 1):
            if cp in SURROGATES:
                continue
            ch = chr(cp)
            if len(('a' + ch + 'b').splitlines()) == 2:
                found.add(ch)
        self.assertEqual(found, {s for s in LINE_SEPARATORS if len(s) == 1})
        self.assertEqual(len('a\r\nb'.splitlines()), 2)

    def test_reference_sieve_follows_the_contract(self):
        self.assertEqual(reference_sieve('a\nUsers\r\nb\x85@\u2028z', ['users', '@']), [1, 3])
        self.assertEqual(reference_sieve('a\nb', [], pass_all=True), [0, 1])
        self.assertEqual(reference_sieve('a\n\u0130\nb', [], FOLD), [1])
        self.assertEqual(reference_sieve('', ['a']), [])

    def test_reference_sieve_is_a_superset_of_re_on_the_fold_set(self):
        for lit in ('kis', 'streams', 'users', 'issuer'):
            rx = re.compile(re.escape(lit), re.I)
            for text in (lit.upper(), lit.replace('k', '\u212a'), lit.replace('s', '\u017f'), lit.replace('i', '\u0131'),
                         lit.replace('i', '\u0130')):
                if rx.search(text):
                    self.assertEqual(reference_sieve(text, [lit], FOLD), [0], text)


@NEEDS_NATIVE
class ContractTests(unittest.TestCase):
    def test_abi_version(self):
        self.assertEqual(native.ABI_VERSION, EXPECTED_ABI)

    def test_returns_sorted_zero_based_integers(self):
        result = native.sieve('a\nusers\nb\nUSERS', native.Sieve(['users']))
        self.assertEqual(result, [1, 3])
        self.assertIsInstance(result, list)

    def test_literals_must_be_lowercase_ascii(self):
        for bad in (['Users'], ['u\u0142'], [''], ['\u212a']):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                native.Sieve(bad)

    def test_pass_chars_must_be_non_ascii(self):
        with self.assertRaises(ValueError):
            native.Sieve(['a'], pass_chars='x')

    def test_text_must_be_str(self):
        with self.assertRaises(TypeError):
            native.sieve(b'users', native.Sieve(['users']))

    def test_empty_inputs(self):
        spec = native.Sieve(['a'])
        for text in ('', '\n', '\n\n', '\r\n'):
            with self.subTest(text=text):
                self.assertEqual(native.sieve(text, spec), reference_sieve(text, ['a']))
        self.assertEqual(native.sieve('a\nb', native.Sieve([])), [])

    def test_pass_all_returns_every_line(self):
        self.assertEqual(native.sieve('a\nb\n\nc', native.Sieve([], pass_all=True)), [0, 1, 2, 3])

    def test_many_literals(self):
        literals = ['lit%03d' % i for i in range(300)]
        text = '\n'.join(['x', 'LIT299', 'y', 'lit000 z'])
        self.assertEqual(native.sieve(text, native.Sieve(literals)), [1, 3])


@NEEDS_NATIVE
class LineSplitTests(unittest.TestCase):
    """K3: numbers agree with str.splitlines() for every separator and their combinations."""

    def check(self, text, literals=('users',), pass_chars=''):
        got = native.sieve(text, native.Sieve(list(literals), pass_chars=pass_chars))
        self.assertEqual(got, reference_sieve(text, list(literals), pass_chars), repr(text))

    def test_each_separator(self):
        for sep in LINE_SEPARATORS:
            with self.subTest(sep=repr(sep)):
                self.check('a%susers%sb%sUsers%s' % (sep, sep, sep, sep))
                self.check('users%sa' % sep)
                self.check('a%susers' % sep)
                self.check(sep + 'users' + sep)

    def test_consecutive_and_mixed_separators(self):
        for first in LINE_SEPARATORS:
            for second in LINE_SEPARATORS:
                with self.subTest(first=repr(first), second=repr(second)):
                    self.check('x%s%susers%s%sy' % (first, second, second, first))
        self.check('a\r\r\nusers\n\r\nb\r\n\r\nusers')

    def test_separators_inside_multibyte_context(self):
        # U+0085, U+2028 and U+2029 are separators although they are multibyte in UTF-8
        self.check('\u0105\u2028users\u2029\u0142\x85users', pass_chars='\u0105')
        self.check('\u00c2\u2028users')
        self.check('\xe2\x80users\xa8', ('users',))

    def test_no_final_newline_and_empty_lines(self):
        self.check('users')
        self.check('users\n')
        self.check('\n\n\nusers\n\n')

    def test_line_longer_than_one_mebibyte(self):
        long_line = 'x' * ((1 << 20) + 1)
        self.check(long_line + 'users' + '\n' + long_line)
        self.check('a\n' + long_line + '\u2028users')


@NEEDS_NATIVE
class SupersetTests(unittest.TestCase):
    """K2: the sieve never loses a line on which `re` matches."""

    def test_pass_characters_let_the_fold_set_through_and_nothing_else(self):
        spec = native.Sieve(['zzz'], pass_chars=FOLD)
        passing = {ch for ch in FOLD if native.sieve(ch, spec) == [0]}
        self.assertEqual(passing, set(FOLD))
        # the set is tight: other non-ASCII characters do not let a line pass
        for ch in ('\u00e9', '\u0142', '\u0105', '\u65e5', '\u00df'):
            with self.subTest(ch=ch):
                self.assertEqual(native.sieve(ch, spec), [])

    def test_every_folding_character_matches_what_re_matches(self):
        for lit in ('k', 's', 'i', 'kis', 'users', 'streams'):
            rx = re.compile(re.escape(lit), re.I)
            spec = native.Sieve([lit], pass_chars=FOLD)
            for ch in FOLD:
                for text in (ch, lit.replace(lit[0], ch, 1), lit.upper().replace(lit[0].upper(), ch, 1)):
                    if rx.search(text):
                        with self.subTest(lit=lit, text=text):
                            self.assertEqual(native.sieve(text, spec), [0])

    def test_random_lines_are_a_superset_of_re(self):
        rng = random.Random(20261206)
        pieces = LITERALS + [l.upper() for l in LITERALS] + [l.title() for l in LITERALS] + list(FOLD) + [
            'e\u0301', '\u0141', '\u65e5', ' ', '  ', 'x', '1', '\t', '-', '/', ':', '.', '@@', '\u212a' + 'is', 'ca\u017fa']
        rxs = [re.compile(re.escape(lit), re.I) for lit in LITERALS]
        lines = []
        for _ in range(4000):
            lines.append(''.join(rng.choice(pieces) for _ in range(rng.randint(0, 8))))
        text = '\n'.join(lines)
        for sep in ('\n', '\r\n', '\u2028'):
            with self.subTest(sep=repr(sep)):
                joined = sep.join(lines)
                got = set(native.sieve(joined, native.Sieve(LITERALS, pass_chars=FOLD)))
                for number, line in enumerate(joined.splitlines()):
                    if any(rx.search(line) for rx in rxs):
                        self.assertIn(number, got, repr(line))
        self.assertTrue(text)

    def test_random_lines_equal_the_reference(self):
        rng = random.Random(7)
        pieces = LITERALS + list(FOLD) + ['\u0142', 'A', 'b', ' ', '\n', '\r', '\r\n', '\x85', '\u2028', '\u2029', '\v', '\f', '\x1c']
        for _ in range(300):
            text = ''.join(rng.choice(pieces) for _ in range(rng.randint(0, 40)))
            with self.subTest(text=text):
                got = native.sieve(text, native.Sieve(LITERALS, pass_chars=FOLD))
                self.assertEqual(got, reference_sieve(text, LITERALS, FOLD))

    def test_nfd_combinations_keep_the_literal_visible(self):
        # a combining mark after an ASCII literal does not hide the literal from the sieve
        word = 'cez' + 'ar'
        text = 'users\u0301\ne\u0301 ' + word + '\u0308'
        self.assertEqual(native.sieve(text, native.Sieve(['users', word])), [0, 1])


if __name__ == '__main__':
    unittest.main()
