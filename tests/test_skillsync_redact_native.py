"""CORE-2120-RMASK, step R (K7): the native variant of the window sieve of the masking.

`redact` gives the text of the frozen copy (`redact_reference`) whatever the native module does, never raises because of the sieve, and says
through `mask_sieve.COUNTS` which search for lines ran: `('finder', 'native')` or `('finder', 'python')` once per search, and
`('error', 'SieveError')` for every `SieveError` the sieve of the masking caught.

`FakeWheelCase` needs no wheel: a faithful stand in for the module (ABI 1) takes the place of `linesieve._load`. `RealWheelTest` runs with the
installed wheel; without one it is skipped, unless `SKILLSYNC_NATIVE=1` asks for the wheel (then it fails).

Secrets are composed at run time, the environment is clean, and no assertion prints a text: a failure names the case only.
"""
import os
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import redact_reference as frozen  # noqa: E402
from skillsync_workflow import common, linesieve, mask_sieve  # noqa: E402

VALUE = 'Hq7' + 'Lm2Zp9' + 'Xw4Rt8Kd'
FILLER = 'plain prose of a long document, nothing to hide here\n' * 5
# three stages that mask, apart from each other: behind the first one the text is another one, so the lines are searched again
TEXT = (FILLER + 'at https://bob:' + VALUE + '@' + 'host.example.test/x\n' + FILLER + 'Bea' + 'rer ' + VALUE + ' y\n' + FILLER
        + 'pass' + 'word = ' + VALUE + ' y\n' + FILLER)
NATIVE, PYTHON, ERROR = ('finder', 'native'), ('finder', 'python'), ('error', 'SieveError')

REQUIRED = os.environ.get(linesieve.ENV) == '1'   # read at import: the tests clear the environment
WHEEL = linesieve._load()
NEEDS_WHEEL = unittest.skipIf(WHEEL is None and not REQUIRED, 'skillsync_native is not installed (no wheel on this machine)')


class Panic(BaseException):
    """What a broken extension may raise: not an `Exception`."""


def ascii_lower(text):
    return text.translate({code: code + 32 for code in range(ord('A'), ord('Z') + 1)})


def honest_lines(text, literals):
    """The contract of `skillsync_native.sieve`: the lines of `str.splitlines()` with a literal, the case of ASCII letters alone folded."""
    return [number for number, line in enumerate(text.splitlines()) if any(literal in ascii_lower(line) for literal in literals)]


def raising(error):
    def answer(_found, _lines):
        raise error('broken on purpose')
    return answer


def honest(found, _lines):
    return found


def on_call(number, broken):
    """The honest answer for every search but the `number`th."""
    calls = []

    def answer(found, lines):
        calls.append(1)
        return broken(found, lines) if len(calls) == number else found
    return answer


INVALID = {
    'a tuple': lambda found, lines: tuple(found),
    'none': lambda found, lines: None,
    'a number past the last line': lambda found, lines: [*found, lines],
    'a negative number': lambda found, lines: [-1, *found],
    'the same number twice': lambda found, lines: [0, 0],
    'a bool': lambda found, lines: [True],
    'a text': lambda found, lines: ['0'],
}


class FakeSpec:
    def __init__(self, literals):
        self.literals = tuple(literals)


class FakeWheel:
    """A stand in for `skillsync_native`. `probe` and `search` are `(honest_answer, number_of_lines) -> answer`; the probe is the question of
    `linesieve` with its one literal `b`. `built` holds the literals of every sieve compiled, `searched` every text asked about."""

    def __init__(self, search=honest, probe=honest, abi=1):
        self.ABI_VERSION = abi
        self._search, self._probe = search, probe
        self.built, self.searched = [], []

    def Sieve(self, literals):
        self.built.append(tuple(literals))
        return FakeSpec(literals)

    def sieve(self, text, spec):
        text.encode('utf-8')   # the real module takes no lone surrogate
        found, lines = honest_lines(text, spec.literals), len(text.splitlines())
        if spec.literals == ('b',):
            return self._probe(found, lines)
        self.searched.append(text)
        return self._search(found, lines)

    def mask_sieves(self):
        return [literals for literals in self.built if literals != ('b',)]


class Case(unittest.TestCase):
    """A clean environment, no machine config, the threshold of the sieve at -1, the native sieve forgotten before and after."""

    def setUp(self):
        absent = os.path.join(tempfile.gettempdir(), 'skillsync-rmask-native-absent-config', 'config.yaml')
        for patch in (mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': absent}, clear=True),
                      mock.patch.object(common, '_windows_environment', lambda: []),
                      mock.patch.object(mask_sieve, 'THRESHOLD', -1)):
            patch.start()
            self.addCleanup(patch.stop)
        mask_sieve.reset()
        self.addCleanup(mask_sieve.reset)

    def choose(self, mode):
        """`SKILLSYNC_NATIVE` for what follows; None: not set."""
        if mode is None:
            os.environ.pop(linesieve.ENV, None)
        else:
            os.environ[linesieve.ENV] = mode

    def redact(self, text=TEXT, case=''):
        """`redact` of `text`, held to the frozen copy. Returns the counters."""
        expected = frozen.redact(text, [])
        with mock.patch.object(mask_sieve, 'COUNTS', Counter()) as counts:
            actual = common.redact(text)
        self.assertTrue(actual == expected, f'redact differs from the frozen copy: {case}')
        self.assertFalse(VALUE in actual, f'not masked: {case}')
        return counts

    def assert_native(self, counts, case=''):
        self.assertGreaterEqual(counts[NATIVE], 2, f'{case}: {dict(counts)}')
        self.assertEqual((counts[PYTHON], [key for key in counts if key[0] == 'error']), (0, []), f'{case}: {dict(counts)}')

    def assert_python(self, counts, case=''):
        """The Python search without an error: not a failure that the sieve of the masking can see."""
        self.assertGreaterEqual(counts[PYTHON], 1, f'{case}: {dict(counts)}')
        self.assertEqual((counts[NATIVE], [key for key in counts if key[0] == 'error']), (0, []), f'{case}: {dict(counts)}')

    def assert_full_after_an_error_behind_the_answer(self):
        """An error of the sieve itself once the native answers are in and two stages have masked (here: in the line condition of a later
        stage): no text masked in part, the error counted, the full pass."""
        rule, broken = mask_sieve.RULES['key-value'], mock.Mock(side_effect=RuntimeError('broken on purpose'))
        with mock.patch.dict(mask_sieve.RULES, {'key-value': rule._replace(line=broken)}):
            counts = self.redact(case='an error behind the native answer')
        self.assertTrue(broken.called, 'the broken condition was not reached')
        self.assertGreaterEqual(counts[NATIVE], 2, dict(counts))
        self.assertEqual({key: number for key, number in counts.items() if key[0] != 'finder'}, {('error', 'RuntimeError'): 1})
        self.assertEqual(counts[PYTHON], 0, dict(counts))

    def assert_refused(self, counts, case=''):
        """The Python search and a `SieveError` counted."""
        self.assertGreaterEqual(counts[PYTHON], 1, f'{case}: {dict(counts)}')
        self.assertGreaterEqual(counts[ERROR], 1, f'{case}: {dict(counts)}')
        self.assertEqual((counts[NATIVE], [key for key in counts if key[0] == 'error' and key != ERROR]), (0, []), f'{case}: {dict(counts)}')


class FakeWheelCase(Case):
    def module(self, wheel):
        """`wheel` in place of the installed module (None: not installed), the sieve forgotten. Returns the mock of `_load`."""
        mask_sieve.reset()
        patcher = mock.patch.object(linesieve, '_load', return_value=wheel)
        load = patcher.start()
        self.addCleanup(patcher.stop)
        return load


class HealthyModuleTest(FakeWheelCase):
    def test_the_module_is_asked_about_the_text_and_counted_as_native(self):
        for mode in (None, '', '1'):
            with self.subTest(mode=mode):
                wheel = FakeWheel()
                self.module(wheel)
                self.choose(mode)
                self.assert_native(self.redact(case=repr(mode)), repr(mode))
                self.assertGreaterEqual(len(wheel.searched), 2)
                self.assertTrue('https://' in wheel.searched[0], 'the first search was not of the text as given')
                self.assertFalse(wheel.searched[-1] == wheel.searched[0], 'the changed text was not searched again')

    def test_the_comparison_sees_a_module_that_hides_lines(self):
        """The control of the equality of every test here: an answer of a valid form that names no line passes every check of `linesieve`, so
        the result follows it."""
        self.module(FakeWheel(search=lambda found, lines: []))
        with mock.patch.object(mask_sieve, 'COUNTS', Counter()) as counts:
            shown = common.redact(TEXT)
        self.assertGreaterEqual(counts[NATIVE], 1)
        self.assertTrue(VALUE in shown, 'the answer of the module has no part in the result')

    def test_one_module_and_one_sieve_for_the_process_until_a_reset(self):
        wheel = FakeWheel()
        load = self.module(wheel)
        for _ in range(3):
            self.assert_native(self.redact())
        self.assertEqual((load.call_count, len(wheel.mask_sieves())), (1, 1))
        mask_sieve.reset()
        self.assert_native(self.redact())
        self.assertEqual((load.call_count, len(wheel.mask_sieves())), (2, 2))

    def test_a_short_text_does_not_load_the_module(self):
        load = self.module(FakeWheel())
        with mock.patch.object(mask_sieve, 'THRESHOLD', 4096):
            self.choose('1')
            counts = self.redact()
        self.assertEqual((load.call_count, counts[NATIVE], counts[PYTHON]), (0, 0, 0))

    def test_polish_letters_keep_the_native_search(self):
        self.module(FakeWheel())
        self.choose('1')
        self.assert_native(self.redact('za\u017c\u00f3\u0142\u0107 g\u0119\u015bl\u0105\n' + TEXT))


    def test_an_error_behind_the_native_answer_leaves_no_text_masked_in_part(self):
        for mode in (None, '1'):
            with self.subTest(mode=mode):
                self.module(FakeWheel())
                self.choose(mode)
                self.assert_full_after_an_error_behind_the_answer()


class SwitchTest(FakeWheelCase):
    def test_zero_never_loads_the_module(self):
        wheel = FakeWheel()
        load = self.module(wheel)
        self.choose('0')
        self.assert_python(self.redact())
        self.assertEqual((load.call_count, wheel.searched), (0, []))

    def test_no_module_is_no_error_unless_it_is_required(self):
        for mode in (None, '0'):
            with self.subTest(mode=mode):
                self.module(None)
                self.choose(mode)
                self.assert_python(self.redact(case=repr(mode)), repr(mode))

    def test_the_required_module_is_missing(self):
        self.module(None)
        self.choose('1')
        self.assert_refused(self.redact())
        counts = self.redact()
        self.assertEqual((counts[NATIVE], counts[PYTHON] >= 1), (0, True))

    def test_a_value_outside_the_list(self):
        for value in ('2', 'yes', '01'):
            with self.subTest(value=value):
                wheel = FakeWheel()
                self.module(wheel)
                self.choose(value)
                self.assert_refused(self.redact(case=value), value)
                self.assertEqual(wheel.searched, [])

    def test_a_reset_reads_the_switch_again(self):
        self.module(FakeWheel())
        self.choose('0')
        self.assert_python(self.redact())
        self.choose('1')
        mask_sieve.reset()
        self.assert_native(self.redact())


class BrokenModuleTest(FakeWheelCase):
    """Every failure with the module required (`1`: a `SieveError`, counted) and in the automatic mode (swallowed by `linesieve`)."""

    def assert_both_modes(self, make):
        """`make()`: a new broken module."""
        for mode, check in (('1', self.assert_refused), (None, self.assert_python)):
            with self.subTest(mode=mode):
                self.module(make())
                self.choose(mode)
                check(self.redact(case=repr(mode)), repr(mode))

    def test_another_abi(self):
        self.assert_both_modes(lambda: FakeWheel(abi=2))

    def test_no_abi_at_all(self):
        self.assert_both_modes(lambda: FakeWheel(abi=None))

    def test_a_wrong_shape_for_every_question(self):
        self.assert_both_modes(lambda: FakeWheel(search=lambda found, lines: tuple(found), probe=lambda found, lines: tuple(found)))

    def test_a_wrong_answer_to_the_probe(self):
        for name, probe in (('no line', lambda found, lines: []), ('every line', lambda found, lines: list(range(lines)))):
            with self.subTest(probe=name):
                self.assert_both_modes(lambda probe=probe: FakeWheel(probe=probe))

    def test_an_exception_at_the_probe(self):
        self.assert_both_modes(lambda: FakeWheel(probe=raising(RuntimeError)))

    def test_a_right_probe_and_then_an_invalid_answer(self):
        for name, search in INVALID.items():
            with self.subTest(answer=name):
                self.assert_both_modes(lambda search=search: FakeWheel(search=search))

    def test_a_right_probe_and_then_an_exception(self):
        for error in (RuntimeError, MemoryError, Panic):
            with self.subTest(error=error.__name__):
                self.assert_both_modes(lambda error=error: FakeWheel(search=raising(error)))

    def test_a_module_that_cannot_be_imported(self):
        for error in (OSError, Panic):
            for mode, check in (('1', self.assert_refused), (None, self.assert_python)):
                with self.subTest(error=error.__name__, mode=mode):
                    mask_sieve.reset()
                    self.choose(mode)
                    with mock.patch.object(linesieve, '_load', side_effect=error('broken on purpose')):
                        check(self.redact(case=error.__name__), error.__name__)

    def test_a_failure_at_the_second_search_of_one_text(self):
        for name, broken in (('invalid answer', INVALID['a tuple']), ('exception', raising(RuntimeError))):
            for mode in ('1', None):
                with self.subTest(failure=name, mode=mode):
                    wheel = FakeWheel(search=on_call(2, broken))
                    self.module(wheel)
                    self.choose(mode)
                    counts = self.redact(case=name)
                    self.assertGreaterEqual(len(wheel.searched), 2, 'the text was not searched a second time')
                    self.assertGreaterEqual(counts[NATIVE], 1, dict(counts))
                    self.assertGreaterEqual(counts[PYTHON], 1, dict(counts))
                    self.assertEqual(counts[ERROR] >= 1, mode == '1', dict(counts))
                    self.assertEqual([key for key in counts if key[0] == 'error' and key != ERROR], [])

    def test_an_automatic_sieve_that_failed_stays_off_until_a_reset(self):
        wheel = FakeWheel(search=on_call(1, raising(RuntimeError)))
        self.module(wheel)
        self.assert_python(self.redact())
        self.assert_python(self.redact())
        self.assertEqual(len(wheel.searched), 1)
        mask_sieve.reset()
        self.assert_native(self.redact())

    def test_an_interrupt_and_an_exit_go_on(self):
        for error in (KeyboardInterrupt, SystemExit):
            for mode in ('1', None):
                for place in ('search', 'probe', 'import'):
                    with self.subTest(error=error.__name__, mode=mode, place=place):
                        self.choose(mode)
                        mask_sieve.reset()
                        load = ({'side_effect': error()} if place == 'import'
                                else {'return_value': FakeWheel(**{place: raising(error)})})
                        with mock.patch.object(linesieve, '_load', **load), self.assertRaises(error):
                            common.redact(TEXT)


class NoNativeAnswerTest(FakeWheelCase):
    """Texts whose lines the native module does not decide."""

    def test_the_reasons_of_the_full_pass_stand_before_the_module(self):
        cases = [('full:letters', f'letter {ascii(letter)}', f'a {letter} b\n' + TEXT) for letter in mask_sieve.FOLD_LETTERS]
        cases += [('full:csi', f'start {ascii(mark)}', f'a {mark}31m b\n' + TEXT) for mark in ('\x1b[', '\\e[', '\\033[')]
        self.assertEqual(len(mask_sieve.FOLD_LETTERS), 4)
        for path, name, text in cases:
            with self.subTest(case=name):
                wheel = FakeWheel(search=lambda found, lines: [])
                self.module(wheel)
                self.choose('1')
                counts = self.redact(text, name)
                self.assertEqual(wheel.searched, [])
                self.assertEqual(dict(counts), {('path', path): 1})

    def test_a_lone_surrogate_takes_the_python_search_without_an_error(self):
        for mode in (None, '1'):
            with self.subTest(mode=mode):
                wheel = FakeWheel()
                self.module(wheel)
                self.choose(mode)
                self.assert_python(self.redact('a \ud800 b\n' + TEXT, 'surrogate'), repr(mode))
                self.assertEqual(wheel.searched, [])
                self.assert_native(self.redact(), 'the next text')


@NEEDS_WHEEL
class RealWheelTest(Case):
    def setUp(self):
        super().setUp()
        self.assertIsNotNone(WHEEL, 'SKILLSYNC_NATIVE=1 and the module skillsync_native is not installed')

    def test_the_wheel_searches_the_lines(self):
        for mode in (None, '1'):
            with self.subTest(mode=mode):
                mask_sieve.reset()
                self.choose(mode)
                self.assert_native(self.redact(case=repr(mode)), repr(mode))

    def test_an_error_behind_the_answer_of_the_wheel(self):
        self.choose('1')
        self.assert_full_after_an_error_behind_the_answer()

    def test_every_line_break_of_splitlines(self):
        self.choose('1')
        for end in ('\n', '\r\n', '\r', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\x85', '\u2028', '\u2029'):
            with self.subTest(end=ascii(end)):
                self.assert_native(self.redact(TEXT.replace('\n', end), ascii(end)), ascii(end))

    def test_the_switch(self):
        for mode, check in (('0', self.assert_python), ('2', self.assert_refused)):
            with self.subTest(mode=mode):
                mask_sieve.reset()
                self.choose(mode)
                check(self.redact(case=mode), mode)

    def test_a_broken_wheel_with_the_module_required(self):
        for name, change in (('another abi', {'ABI_VERSION': linesieve.ABI_VERSION + 1}), ('a wrong answer', {'sieve': lambda text, spec: []}),
                             ('an exception', {'sieve': mock.Mock(side_effect=RuntimeError('broken on purpose'))})):
            with self.subTest(case=name):
                wrong = mock.Mock(wraps=WHEEL)
                wrong.configure_mock(**{'ABI_VERSION': linesieve.ABI_VERSION, **change})
                mask_sieve.reset()
                self.choose('1')
                with mock.patch.object(linesieve, '_load', return_value=wrong):
                    self.assert_refused(self.redact(case=name), name)

    def test_a_lone_surrogate(self):
        self.choose('1')
        self.assert_python(self.redact('a \ud800 b\n' + TEXT, 'surrogate'))


if __name__ == '__main__':
    unittest.main()
