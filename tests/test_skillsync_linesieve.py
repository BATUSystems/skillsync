"""Tests of the line sieve wrapper (CORE-2900-R1, step S3): `skillsync_workflow/linesieve.py` and its use by the leak scanner.

The native module is replaced by a pure Python stand-in that keeps its contract (`Sieve(literals)`, `sieve(text, spec) -> list[int]`, `ABI_VERSION`),
so these tests run on every machine, with or without a wheel. The real module has its own tests (test_skillsync_native_sieve). All names the guard
catches are SYNTHETIC and composed at run time.
"""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow import linesieve  # noqa: E402
from skillsync_workflow.security import attribution, leakguard  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
HOME = '/ho' + 'me'
AT = chr(64)


def ascii_lower(text):
    return text.translate({c: c + 32 for c in range(ord('A'), ord('Z') + 1)})


class FakeNative:
    """The contract of the native module in pure Python; `answer` overrides the result and `raises` the exception, to test the validation."""
    ABI_VERSION = linesieve.ABI_VERSION

    class Sieve:
        def __init__(self, literals, pass_chars='', pass_all=False):
            self.literals = list(literals)

    def __init__(self, answer=None, raises=None, abi=linesieve.ABI_VERSION):
        self.answer, self.raises, self.ABI_VERSION, self.calls = answer, raises, abi, 0

    def sieve(self, text, spec):
        self.calls += 1
        if self.raises is not None:
            raise self.raises
        if self.answer is not None:
            return self.answer
        return [n for n, line in enumerate(text.splitlines()) if any(lit in ascii_lower(line) for lit in spec.literals)]


def patched(native):
    return mock.patch.object(linesieve, '_load', return_value=native)


class ModeTests(unittest.TestCase):
    def test_values(self):
        self.assertEqual(linesieve.mode({}), 'auto')
        self.assertEqual(linesieve.mode({linesieve.ENV: ''}), 'auto')
        self.assertEqual(linesieve.mode({linesieve.ENV: '0'}), 'off')
        self.assertEqual(linesieve.mode({linesieve.ENV: '1'}), 'on')

    def test_any_other_value_is_an_error(self):
        for value in ('2', 'yes', ' 1', '01', 'off'):
            with self.subTest(value=value), self.assertRaises(linesieve.SieveError):
                linesieve.mode({linesieve.ENV: value})


class LiteralsTests(unittest.TestCase):
    def test_good(self):
        self.assertEqual(linesieve.check_literals(['abc', '@', 'a b']), ('abc', '@', 'a b'))
        self.assertEqual(linesieve.check_literals([], empty=True), ())

    def test_bad(self):
        for bad in ([], [''], ['Abc'], ['zażółć'], ['a\nb'], ['a\u2028b'], [1], 'abc', None, ['a\x85b']):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                linesieve.check_literals(bad)


class CreateTests(unittest.TestCase):
    def test_off_and_no_literals_give_no_sieve(self):
        with patched(FakeNative()) as load:
            self.assertIsNone(linesieve.LineSieve.create(['a'], {linesieve.ENV: '0'}))
            self.assertIsNone(linesieve.LineSieve.create(None, {}))
            load.assert_not_called()

    def test_without_the_module(self):
        with patched(None):
            self.assertIsNone(linesieve.LineSieve.create(['a'], {}))
            self.assertIsNone(linesieve.LineSieve.create(['a'], {linesieve.ENV: ''}))
            with self.assertRaises(linesieve.SieveError):
                linesieve.LineSieve.create(['a'], {linesieve.ENV: '1'})

    def test_wrong_abi(self):
        with patched(FakeNative(abi=99)):
            self.assertIsNone(linesieve.LineSieve.create(['a'], {}))
            with self.assertRaises(linesieve.SieveError):
                linesieve.LineSieve.create(['a'], {linesieve.ENV: '1'})

    def test_a_build_failure(self):
        native = FakeNative()
        native.Sieve = mock.Mock(side_effect=RuntimeError('boom'))
        with patched(native):
            self.assertIsNone(linesieve.LineSieve.create(['a'], {}))
            with self.assertRaises(linesieve.SieveError):
                linesieve.LineSieve.create(['a'], {linesieve.ENV: '1'})

    def test_a_bad_environment_value_is_an_error_even_without_the_module(self):
        with patched(None), self.assertRaises(linesieve.SieveError):
            linesieve.LineSieve.create(['a'], {linesieve.ENV: 'maybe'})


class CandidatesTests(unittest.TestCase):
    def sieve(self, native, env=None):
        with patched(native):
            return linesieve.LineSieve.create(['abc'], env or {})

    def candidates(self, sieve, text):
        return sieve.candidates(text, text.splitlines())

    def test_the_numbers_follow_splitlines(self):
        sieve = self.sieve(FakeNative())
        text = 'x\nABC\r\ny\u2028abc\x85z\n'
        self.assertEqual(self.candidates(sieve, text), [1, 3])

    def test_no_lines(self):
        self.assertEqual(self.candidates(self.sieve(FakeNative()), ''), [])

    def test_a_non_ascii_line_always_passes(self):
        sieve = self.sieve(FakeNative())
        self.assertEqual(self.candidates(sieve, 'plain\nżółć\nabc'), [1, 2])

    def test_a_lone_surrogate_is_a_full_scan_not_an_error(self):
        native = FakeNative()
        sieve = self.sieve(native, {linesieve.ENV: '1'})
        self.assertIsNone(self.candidates(sieve, 'abc\n\ud800\n'))
        self.assertEqual(native.calls, 0)

    def test_invalid_answers_in_auto_mode_switch_the_sieve_off(self):
        for bad in ([1, 1], [2, 1], [-1], [5], [True], ['0'], (0,), None, 'x', [0.0]):
            with self.subTest(answer=bad):
                native = FakeNative(answer=bad)
                if bad is None:   # None means "compute"; use a non-list instead
                    native = FakeNative(answer=0)
                sieve = self.sieve(native)
                self.assertIsNone(self.candidates(sieve, 'a\nb\nc'))
                self.assertIsNone(self.candidates(sieve, 'abc'), 'once off, the sieve stays off')

    def test_invalid_answers_in_required_mode_are_errors(self):
        for bad in ([1, 1], [9], [True], 'x'):
            with self.subTest(answer=bad):
                sieve = self.sieve(FakeNative(answer=bad), {linesieve.ENV: '1'})
                with self.assertRaises(linesieve.SieveError):
                    self.candidates(sieve, 'a\nb')

    def test_exceptions_of_the_module(self):
        class Panic(BaseException):
            pass
        for error in (RuntimeError('x'), Panic('x'), ValueError('x')):
            with self.subTest(error=type(error).__name__):
                self.assertIsNone(self.candidates(self.sieve(FakeNative(raises=error)), 'abc'))
                with self.assertRaises(linesieve.SieveError) as caught:
                    self.candidates(self.sieve(FakeNative(raises=error), {linesieve.ENV: '1'}), 'abc')
                self.assertNotIn('abc', str(caught.exception), 'the message never holds the scanned text')

    def test_interrupts_are_not_swallowed(self):
        for error in (KeyboardInterrupt(), SystemExit(1), GeneratorExit()):
            for env in ({}, {linesieve.ENV: '1'}):
                with self.subTest(error=type(error).__name__, env=env), self.assertRaises(type(error)):
                    self.candidates(self.sieve(FakeNative(raises=error), env), 'abc')


class PrefilterDataTests(unittest.TestCase):
    """Every builtin rule has a prefilter and the prefilter is a substring of EVERY match of its rule (the sieve is a superset)."""

    def rules(self):
        return leakguard.load_patterns().patterns

    def test_every_builtin_rule_has_a_prefilter(self):
        self.assertTrue(self.rules())
        for rule in self.rules():
            with self.subTest(rule=rule.id):
                self.assertTrue(rule.prefilter, rule.id)
                linesieve.check_literals(list(rule.prefilter))

    SAMPLES = {
        'd27-source': ['Open' + 'Mercato', 'open_' + 'mercato', 'OPEN-' + 'MERCATO'],
        'd27-skill-names': ['om-' + 'spec', 'OM-' + 'review-x', 'om-' + 'pipeline_y'],
        'd27-person': ['Cez' + 'ar', 'cez' + 'arowi', 'CEZ' + 'ARZE'],
        'd27-icons-a': ['Luc' + 'ide', 'LUC' + 'IDE'],
        'd27-icons-b': ['Fea' + 'ther', 'FEA' + 'THER'],
        'home-linux': [HOME + '/alice', HOME + '/<user>/x', HOME + '/a.b'],
        'home-windows': ['C:\\Us' + 'ers\\bob', 'd:/US' + 'ERS/x', 'C:\\\\Us' + 'ers\\\\z'],
        'email': ['alice' + AT + 'example.org', 'a.b+c' + AT + 'x.y.zz'],
        'attr-claude-footer': ['Generated ' + 'with Claude', 'GENERATED ' + 'BY [Claude Code]'],
        'attr-ai-tool-footer': ['Generated ' + 'with Codex.', 'generated ' + 'by Cursor'],
        'attr-made-with': ['Made ' + 'with Cursor', 'MADE ' + 'WITH [Claude]'],
        'attr-tool-link': ['claude.com/' + 'claude-code', 'https://CLAUDE.COM/' + 'claude-code/x'],
        'attr-session-trailer': ['Claude-' + 'Session: abc', 'CLAUDE-SESSION: x'],
        'attr-coauthor-name': ['Co-Authored-' + 'By: Claude Code', 'assisted-by: Codex'],
        'attr-coauthor-address': ['Co-Authored-' + 'By: Z <a' + AT + 'anthropic.com>', 'Generated-by: x <claude' + AT + 'users.noreply.github.com>'],
    }

    def test_the_prefilter_is_in_every_match_of_its_rule(self):
        rules = {rule.id: rule for rule in self.rules()}
        self.assertEqual(set(rules), set(self.SAMPLES), 'every builtin rule needs samples here')
        for rule_id, samples in self.SAMPLES.items():
            for sample in samples:
                with self.subTest(rule=rule_id, sample=sample):
                    match = rules[rule_id].compiled.search(sample)
                    self.assertIsNotNone(match, 'the sample must match its rule')
                    self.assertTrue(any(literal in ascii_lower(sample) for literal in rules[rule_id].prefilter))

    def test_the_check_can_fail(self):
        rule = {rule.id: rule for rule in self.rules()}['home-linux']
        self.assertFalse(any(literal in ascii_lower(HOME + '/alice') for literal in ('zzz',)))
        self.assertTrue(any(literal in ascii_lower(HOME + '/alice') for literal in rule.prefilter))

    def test_attribution_rules_carry_theirs(self):
        rules = attribution.load()['patterns']
        self.assertTrue(rules)
        for rule in rules:
            with self.subTest(rule=rule['id']):
                self.assertTrue(rule.get('prefilter'), rule['id'])

    def test_a_pattern_file_ignores_the_prefilter(self):
        import tempfile
        import yaml
        data = {'schema': leakguard.SCHEMA, 'patterns': [{'id': 'x1', 'category': 'owner-path', 'regex': 'zzz', 'prefilter': ['qqq']}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'p.yaml'
            path.write_text(yaml.safe_dump(data), encoding='utf-8')
            loaded = leakguard.load_patterns(path, 'target')
        self.assertEqual([rule.id for rule in loaded.patterns], ['x1'])
        self.assertTrue(all(rule.prefilter is None for rule in loaded.patterns))

    def test_a_bad_builtin_prefilter_is_refused(self):
        data = {'schema': leakguard.SCHEMA, 'patterns': [{'id': 'x1', 'category': 'owner-path', 'regex': 'zzz', 'prefilter': ['Zzz']}]}
        with self.assertRaises(leakguard.LeakguardError):
            leakguard.parse_patterns(data, 'builtin', prefilter=True)

    def test_a_pattern_without_a_prefilter_switches_the_sieve_off(self):
        import dataclasses
        with patched(FakeNative()):
            scanner = leakguard.prepare(target=None).scanner()
            self.assertIsNotNone(scanner._sieve())
            scanner = leakguard.prepare(target=None).scanner()
            scanner.patterns = leakguard.PatternSet(
                [dataclasses.replace(scanner.patterns.patterns[0], prefilter=None)] + scanner.patterns.patterns[1:], scanner.patterns.allow)
            self.assertIsNone(scanner._sieve())


class ScanEquivalenceTests(unittest.TestCase):
    """K1: with the sieve and without it the scan reports the same findings (every mode, folded and accented spellings)."""

    TEXTS = [
        'nothing here\nsecond line\n',
        f'a\nsee {HOME}/alice/x\nb\n',
        f'mail me: someone{chr(64)}example.org\n\nlast',
        'Generated ' + 'with a tool\nCo-Authored-' + 'By: Model <m@example.org>\n',
        'Made ' + 'with care\r\nclaude-session: abc\r\n',
        'żółć ' + HOME + '/bob\nÅ line\n\u2028tail ' + chr(64) + '\n',
        'x\ud800y\n' + HOME + '/z\n',
        'C:\\Us' + 'ers\\carol\\file\n',
        '',
    ]

    def scan(self, text, env):
        with mock.patch.dict('os.environ', env, clear=False), patched(FakeNative()):
            prepared = leakguard.prepare(target=None)
            return leakguard.scan_texts([('docs/a.md', text)], prepared)

    def test_same_findings_with_and_without_the_sieve(self):
        for text in self.TEXTS:
            with self.subTest(text=text[:20]):
                with_sieve = self.scan(text, {linesieve.ENV: ''})
                without = self.scan(text, {linesieve.ENV: '0'})
                self.assertEqual(json.dumps(with_sieve, sort_keys=True), json.dumps(without, sort_keys=True))

    def test_the_sieve_is_really_used(self):
        native = FakeNative()
        with mock.patch.dict('os.environ', {linesieve.ENV: ''}), patched(native):
            prepared = leakguard.prepare(target=None)
            report = leakguard.scan_texts([('docs/a.md', f'x\nsee {HOME}/alice/x\n')], prepared)
        self.assertEqual(report['status'], 'FAIL')
        self.assertGreater(native.calls, 0)

    def test_a_sieve_that_loses_a_line_is_caught_by_this_test(self):
        """Mutation: a native answer with no candidates hides the finding; the equivalence test above would fail on it."""
        text = f'x\nsee {HOME}/alice/x\n'
        with mock.patch.dict('os.environ', {linesieve.ENV: ''}), patched(FakeNative(answer=[])):
            hidden = leakguard.scan_texts([('docs/a.md', text)], leakguard.prepare(target=None))
        self.assertEqual(hidden['status'], 'PASS')
        self.assertEqual(self.scan(text, {linesieve.ENV: '0'})['status'], 'FAIL')

    def test_without_the_union_of_non_ascii_lines_a_folded_spelling_would_be_lost(self):
        with patched(FakeNative()):
            sieve = linesieve.LineSieve.create(['ss'], {})
        text = 'plain\nStra\u00dfe\n'
        self.assertEqual(sieve.candidates(text, text.splitlines()), [1])

    def test_required_mode_without_the_module_is_blocked_not_silent(self):
        with mock.patch.dict('os.environ', {linesieve.ENV: '1'}), patched(None):
            with self.assertRaises(leakguard.LeakguardError):
                leakguard.scan_texts([('a.md', 'x')], leakguard.prepare(target=None))


if __name__ == '__main__':
    unittest.main()
