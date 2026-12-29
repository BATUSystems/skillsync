"""MASK-5 S3: `common.redact` and the hidden characters that are not of the category Cf (combining grapheme joiner, Hangul fillers, Khmer vowels, Mongolian and
other variation selectors, characters reserved as default ignorable). A secret split by one of them is still masked. The table is written out here, not read
from `unicodedata` (there is no property for it); the tests tie the table of `common._INVISIBLE` to this list and to the categories of this Python."""
import os
import sys
import time
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from skillsync_workflow import common  # noqa: E402
from skillsync_workflow.common import _FORMAT_HINT, _HIDDEN_HINT, _INVISIBLE, _without_format_characters, redact  # noqa: E402


sys.path.insert(0, str(Path(__file__).resolve().parent))   # tests/: secret_env
from secret_env import clean_environ  # noqa: E402


def setUpModule():
    """MASK-TESTENV: the module runs without the secrets of the machine (`tests/secret_env.py`); its own patches of `os.environ` add to that."""
    patcher = clean_environ()
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


VALUE = 'hunter2hunter2'
RANGES = [(0x034F, 0x034F), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180D), (0x180F, 0x180F), (0x2065, 0x2065), (0x3164, 0x3164),
          (0xFE00, 0xFE0F), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0xE0000, 0xE0000), (0xE0002, 0xE001F), (0xE0080, 0xE00FF), (0xE0100, 0xE01EF),
          (0xE01F0, 0xE0FFF)]
EXPECTED = {chr(code) for low, high in RANGES for code in range(low, high + 1)}
# the ones the plan names (spec, problem 3): each must be masked behind
NAMED = ['\u034f', '\u115f', '\u1160', '\u17b4', '\u17b5', '\u180b', '\u180c', '\u180d', '\u180f', '\u3164', '\ufe00', '\ufe0f', '\uffa0', '\U000e0100', '\U000e01ef']


def sample(chars):
    """One character of each kind of the table (the ends of every range and one inside), to keep the number of cases low."""
    picked = []
    for low, high in RANGES:
        picked += sorted({chr(low), chr(high), chr((low + high) // 2)})
    return picked


class TheTable(unittest.TestCase):
    def test_the_table_is_exactly_this_list(self) -> None:
        found = {chr(code) for code in range(sys.maxunicode + 1) if _INVISIBLE.fullmatch(chr(code))}
        self.assertEqual(sorted(map(hex, map(ord, found - EXPECTED))), [])
        self.assertEqual(sorted(map(hex, map(ord, EXPECTED - found))), [])

    def test_no_character_of_the_table_is_visible_or_a_letter_of_a_script_in_use(self) -> None:
        # a new Unicode version may give one of them another category: this test then says which
        categories = {char: unicodedata.category(char) for char in EXPECTED}
        wrong = {hex(ord(char)): cat for char, cat in categories.items() if cat not in ('Mn', 'Lo', 'Mc', 'Cn', 'Cf')}
        self.assertEqual(wrong, {})

    def test_the_named_characters_are_in_the_table(self) -> None:
        self.assertEqual([hex(ord(char)) for char in NAMED if char not in EXPECTED], [])

    def test_the_quick_look_covers_the_table_and_every_format_character(self) -> None:
        self.assertEqual([hex(ord(char)) for char in EXPECTED if not _HIDDEN_HINT.search(char)], [])
        missing = [hex(code) for code in range(sys.maxunicode + 1) if unicodedata.category(chr(code)) == 'Cf' and not _HIDDEN_HINT.search(chr(code))]
        self.assertEqual(missing, [])

    def test_a_polish_text_takes_the_fast_path(self) -> None:
        self.assertIsNone(_HIDDEN_HINT.search('Zażółć gęślą jaźń, ŁÓDŹ — „cytat” … ©'))

    def test_the_filter_removes_the_table_and_the_format_characters_and_nothing_else(self) -> None:
        self.assertEqual(_without_format_characters('a\u3164b\u200bc\ufe0fd\U000e0100e'), 'abcde')
        self.assertEqual(_without_format_characters('Zażółć'), 'Zażółć')
        self.assertEqual(_without_format_characters('x\ufe0fy'), 'xy')


class MaskedBehindTheCharacter(unittest.TestCase):
    def test_a_key_split_by_a_hidden_character_is_still_a_key(self) -> None:
        for char in sample(EXPECTED) + NAMED:
            with self.subTest(char=hex(ord(char))):
                self.assertNotIn(VALUE, redact(f'pass{char}word={VALUE}'))
                self.assertNotIn(VALUE, redact(f'to{char}ken: {VALUE}'))

    def test_a_value_split_by_a_hidden_character_is_masked(self) -> None:
        for char in sample(EXPECTED) + NAMED:
            with self.subTest(char=hex(ord(char))):
                self.assertEqual(redact(f'password={VALUE[:6]}{char}{VALUE[6:]} end'), 'password=[REDACTED] end')

    def test_the_result_with_a_hit_holds_no_hidden_character(self) -> None:
        masked = redact(f'to\u3164ken={VALUE} \ufe0f')
        self.assertFalse(_INVISIBLE.search(masked))
        self.assertIn('[REDACTED]', masked)

    def test_a_secret_of_the_environment_that_holds_a_hidden_character_is_masked(self) -> None:
        secret = 'Zk3mQp9\ufe0fLw2x'
        with mock.patch.dict(os.environ, {'DB_PASSWORD': secret}):
            self.assertEqual(redact(f'a {secret} b password=hunter2hunter2'), 'a [REDACTED] b password=[REDACTED]')

    def test_the_whole_table_in_one_text(self) -> None:
        text = 'password=' + VALUE[:4] + ''.join(sorted(EXPECTED)) + VALUE[4:]
        self.assertEqual(redact(text), 'password=[REDACTED]')


class NothingToHide(unittest.TestCase):
    def test_a_text_without_a_secret_keeps_its_characters(self) -> None:
        for text in ('family: \U0001f468\u200d\U0001f469\u200d\U0001f467', 'heart \u2764\ufe0f ok', 'x\u3164y', 'a\U000e0100b', 'Zażółć\u034f', 'plain \ufe0e text'):
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)

    def test_a_text_with_emoji_selectors_is_not_slow(self) -> None:
        text = ('heart \u2764\ufe0f and a plain sentence without a secret. ' * 20000)[:1 << 20]
        started = time.perf_counter()
        self.assertEqual(redact(text), text)
        self.assertLess(time.perf_counter() - started, 10.0)


if __name__ == '__main__':
    unittest.main()
