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
    """The contract of the native module in pure Python; `answer` overrides the result and `raises` the exception, to test the validation.
    The probe of `LineSieve.create` gets the right answer (not counted in `calls`) unless `probe_ok` is False: then `answer`/`raises` apply to it too."""
    ABI_VERSION = linesieve.ABI_VERSION

    class Sieve:
        def __init__(self, literals, pass_chars='', pass_all=False):
            self.literals = list(literals)

    def __init__(self, answer=None, raises=None, abi=linesieve.ABI_VERSION, probe_ok=True):
        self.answer, self.raises, self.ABI_VERSION, self.calls, self.probe_ok, self.probes = answer, raises, abi, 0, probe_ok, 0

    def sieve(self, text, spec):
        if text == linesieve._PROBE_TEXT and self.probe_ok:
            self.probes += 1
            return [n for n, line in enumerate(text.splitlines()) if any(lit in ascii_lower(line) for lit in spec.literals)]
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


class LoadTests(unittest.TestCase):
    def test_a_broken_wheel_is_not_a_traceback(self):
        with mock.patch.object(linesieve, '_load', side_effect=AttributeError('broken')):
            self.assertIsNone(linesieve.LineSieve.create(['a'], {}))
            with self.assertRaises(linesieve.SieveError):
                linesieve.LineSieve.create(['a'], {linesieve.ENV: '1'})

    def test_an_interrupt_while_importing_is_not_swallowed(self):
        with mock.patch.object(linesieve, '_load', side_effect=KeyboardInterrupt()), self.assertRaises(KeyboardInterrupt):
            linesieve.LineSieve.create(['a'], {})

    def test_an_interrupt_while_building_is_not_swallowed(self):
        native = FakeNative()
        native.Sieve = mock.Mock(side_effect=KeyboardInterrupt())
        with patched(native), self.assertRaises(KeyboardInterrupt):
            linesieve.LineSieve.create(['a'], {})

    def test_bad_literals_are_refused_in_both_modes(self):
        with patched(FakeNative()):
            self.assertIsNone(linesieve.LineSieve.create(['Bad'], {}))
            with self.assertRaises(linesieve.SieveError):
                linesieve.LineSieve.create(['Bad'], {linesieve.ENV: '1'})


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

    def test_non_ascii_lines_are_added_unless_the_caller_turns_that_off(self):
        sieve = self.sieve(FakeNative())
        text = 'plain\nżółć\nabc\nżółć abc'
        lines = text.splitlines()
        self.assertEqual(sieve.candidates(text, lines), [1, 2, 3])
        self.assertEqual(sieve.candidates(text, lines, non_ascii=True), [1, 2, 3])
        self.assertEqual(sieve.candidates(text, lines, non_ascii=False), [2, 3])
        for other in (None, 0, ''):
            self.assertEqual(sieve.candidates(text, lines, non_ascii=other), [1, 2, 3])

    def test_without_the_non_ascii_lines_an_invalid_answer_is_still_refused(self):
        text = 'a\nż'
        for bad in ([1, 1], [2], [True], 'x'):
            with self.subTest(answer=bad):
                sieve = self.sieve(FakeNative(answer=bad))
                self.assertIsNone(sieve.candidates(text, text.splitlines(), non_ascii=False))
                self.assertIsNone(sieve.candidates('abc', ['abc'], non_ascii=False), 'once off, the sieve stays off')
                sieve = self.sieve(FakeNative(answer=bad), {linesieve.ENV: '1'})
                with self.assertRaises(linesieve.SieveError):
                    sieve.candidates(text, text.splitlines(), non_ascii=False)

    def test_without_the_non_ascii_lines_a_lone_surrogate_is_still_a_full_scan(self):
        native = FakeNative()
        sieve = self.sieve(native, {linesieve.ENV: '1'})
        text = 'abc\n\ud800\n'
        self.assertIsNone(sieve.candidates(text, text.splitlines(), non_ascii=False))
        self.assertEqual(native.calls, 0)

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

    def test_the_number_of_the_last_line_is_the_limit(self):
        sieve = self.sieve(FakeNative(answer=[3]))
        self.assertIsNone(self.candidates(sieve, 'a\nb\nc'))   # three lines: 0, 1, 2
        self.assertEqual(self.candidates(self.sieve(FakeNative(answer=[2])), 'a\nb\nc'), [2])

    def test_the_error_carries_no_chain_with_the_text(self):
        sieve = self.sieve(FakeNative(raises=RuntimeError(HOME + '/secret-line')), {linesieve.ENV: '1'})
        with self.assertRaises(linesieve.SieveError) as caught:
            self.candidates(sieve, 'abc')
        self.assertIsNone(caught.exception.__cause__)
        self.assertIsNone(caught.exception.__context__)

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
                    self.assertTrue(any(literal in ascii_lower(match.group(0)) for literal in rules[rule_id].prefilter))

    def test_the_check_can_fail(self):
        """A wrong prefilter is caught by the same assertion: the literal of another rule is not in the sample."""
        rules = {rule.id: rule for rule in self.rules()}
        self.assertFalse(any(literal in ascii_lower(self.SAMPLES['home-linux'][0]) for literal in rules['email'].prefilter))
        match = rules['d27-icons-a'].compiled.search(self.SAMPLES['d27-icons-a'][0])
        self.assertTrue(any(literal in ascii_lower(match.group(0)) for literal in rules['d27-icons-a'].prefilter))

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


def _parser():
    try:
        import re._parser as parser   # Python 3.11+
    except ImportError:   # pragma: no cover - older Pythons
        import sre_parse as parser
    return parser


def generated_matches(pattern):
    """Texts built from the parse tree of `pattern` that together take every branch of every alternation and every optional part both
    ways (a set of a class: its first member, a repeat: its minimum, at least once). Lookarounds and anchors add nothing; a text that the
    whole pattern then does not match is left out by the caller."""
    parser = _parser()
    constants = parser if hasattr(parser, 'LITERAL') else __import__('re._constants', fromlist=['LITERAL'])
    category_chars = {constants.CATEGORY_DIGIT: '1', constants.CATEGORY_WORD: 'a', constants.CATEGORY_SPACE: ' ',
                      constants.CATEGORY_NOT_DIGIT: 'a', constants.CATEGORY_NOT_WORD: ' ', constants.CATEGORY_NOT_SPACE: 'a'}

    def one_of(items):
        negate = any(op is constants.NEGATE for op, _ in items)
        if negate:
            banned = {chr(value) for op, value in items if op is constants.LITERAL}
            return next(c for c in 'xq1 ' if c not in banned)
        for op, value in items:
            if op is constants.LITERAL:
                return chr(value)
            if op is constants.RANGE:
                return chr(value[0])
            if op is constants.CATEGORY:
                return category_chars.get(value, 'a')
        return 'a'

    def options(tree):
        """Every option of a sequence: the i-th text takes the i-th option of each part (or its last), so each option of each part occurs."""
        parts = []
        for op, value in tree:
            if op is constants.LITERAL:
                parts.append([chr(value)])
            elif op is constants.NOT_LITERAL:
                parts.append(['x' if value != ord('x') else 'q'])
            elif op is constants.ANY:
                parts.append(['x'])
            elif op is constants.IN:
                parts.append([one_of(value)])
            elif op is constants.BRANCH:
                parts.append([text for branch in value[1] for text in options(branch)])
            elif op is constants.SUBPATTERN:
                parts.append(options(value[-1]))
            elif op in (constants.MAX_REPEAT, constants.MIN_REPEAT, getattr(constants, 'POSSESSIVE_REPEAT', None)):
                low, high, body = value
                inner = options(body)
                count = max(low, 1)
                texts = [text * count for text in inner] if high else ['']
                if low == 0 and high:
                    texts.append('')
                parts.append(texts)
            else:   # AT, ASSERT, ASSERT_NOT, GROUPREF...: no text of their own
                parts.append([''])
        width = max((len(part) for part in parts), default=1)
        return [''.join(part[min(i, len(part) - 1)] for part in parts) for i in range(width)]

    texts = options(parser.parse(pattern.pattern, pattern.flags))
    return texts + [text.swapcase() for text in texts]


class PrefilterGenericTests(unittest.TestCase):
    """R1 S6 review m3: the prefilter of each builtin rule against matches generated from the rule itself (every branch of every alternation),
    not only against hand-picked samples; and the mutation that the check must catch."""

    def rules(self):
        return leakguard.load_patterns().patterns

    def matches(self, rule):
        found = []
        for text in generated_matches(rule.compiled):
            for line in text.splitlines() or [text]:
                match = rule.compiled.search(line)
                if match:
                    found.append(match.group(0))
        return found

    def test_every_generated_match_holds_the_prefilter(self):
        for rule in self.rules():
            matches = self.matches(rule)
            with self.subTest(rule=rule.id):
                self.assertTrue(matches, 'the generator must reach the rule')
                for match in matches:
                    self.assertTrue(any(literal in ascii_lower(match) for literal in rule.prefilter), (rule.id, match))

    def test_every_branch_of_an_alternation_is_generated(self):
        rules = {rule.id: rule for rule in self.rules()}
        for rule_id, words in (('d27-person', ['ceza' + 'rowi', 'ceza' + 'rem']), ('d27-skill-names', ['om-' + 'judge', 'om-' + 'evolve']),
                               ('attr-ai-tool-footer', ['windsurf', 'devin']), ('attr-made-with', ['copilot'])):
            joined = ' '.join(ascii_lower(match) for match in self.matches(rules[rule_id]))
            for word in words:
                with self.subTest(rule=rule_id, word=word):
                    self.assertIn(word, joined)

    def test_a_wrong_literal_is_caught(self):
        """Mutation: a literal that is not in every match (a letter more, or the literal of another rule) fails the same check."""
        for rule in self.rules():
            for wrong in (rule.prefilter[0] + 'q', '/home/' if rule.prefilter[0] != '/home/' else 'users'):
                with self.subTest(rule=rule.id, wrong=wrong):
                    self.assertFalse(all(wrong in ascii_lower(match) for match in self.matches(rule)))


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

    def test_only_the_candidate_lines_are_scanned(self):
        scanned = []
        with mock.patch.dict('os.environ', {linesieve.ENV: ''}), patched(FakeNative()):
            scanner = leakguard.prepare(target=None).scanner()
            scanner.line = lambda line, *args, **kwargs: scanned.append(line)
            scanner.text('plain one\nsee ' + HOME + '/x\nplain two\n', 'docs/a.md', 'docs/a.md', '', False)
        self.assertEqual(scanned, ['see ' + HOME + '/x'])

    def test_replacing_patterns_or_matcher_after_the_first_scan_rebuilds_the_sieve(self):
        import dataclasses
        with patched(FakeNative()):
            scanner = leakguard.prepare(target=None).scanner()
            first = scanner._sieve()
            self.assertIsNotNone(first)
            self.assertIs(scanner._sieve(), first, 'unchanged: the same sieve')
            rules = scanner.patterns.patterns
            scanner.patterns = leakguard.PatternSet([dataclasses.replace(rules[0], prefilter=None)] + rules[1:], scanner.patterns.allow)
            self.assertIsNone(scanner._sieve())
            scanner.patterns = leakguard.PatternSet(rules, scanner.patterns.allow)
            self.assertIsNotNone(scanner._sieve())
            scanner.matcher.terms = list(scanner.matcher.terms) + leakguard.parse_identity(
                {'schema': 1, 'layer': 'x', 'terms': [{'term': 'Qwertyuiop', 'kind': 'org'}]}).terms
            self.assertIn('qwertyuiop', scanner._sieve()._spec.literals)

    def test_the_leak_guard_asks_for_the_non_ascii_lines(self):
        """The option of `candidates` that drops the lines outside ASCII belongs to the masking: the guard must call it without."""
        text = f'x\nżółć {HOME}/alice/x\n'
        with mock.patch.dict('os.environ', {linesieve.ENV: ''}), patched(FakeNative()), \
                mock.patch.object(linesieve.LineSieve, 'candidates', autospec=True, side_effect=linesieve.LineSieve.candidates) as asked:
            leakguard.scan_texts([('docs/a.md', text)], leakguard.prepare(target=None))
        self.assertGreater(asked.call_count, 0)
        for call in asked.call_args_list:
            self.assertEqual((len(call.args), call.kwargs), (3, {}))   # the sieve, the text, its lines

    def test_a_sieve_that_loses_a_line_is_caught_by_this_test(self):
        """Mutation: a native answer with no candidates hides the finding; the equivalence test above would fail on it. (A module that
        answers the probe right and loses lines only on real texts: the probe cannot see it, this test can.)"""
        text = f'x\nsee {HOME}/alice/x\n'
        with mock.patch.dict('os.environ', {linesieve.ENV: ''}), patched(FakeNative(answer=[])):
            hidden = leakguard.scan_texts([('docs/a.md', text)], leakguard.prepare(target=None))
        self.assertEqual(hidden['status'], 'PASS')
        self.assertEqual(self.scan(text, {linesieve.ENV: '0'})['status'], 'FAIL')

    def test_a_module_that_answers_the_probe_wrong_is_never_trusted(self):
        """R1 S6 review m1: a module with the right ABI and an answer of the right shape but the wrong meaning (an old prototype wheel, a
        foreign module, `[]` for everything) falls back to the full scan in auto mode and is BLOCKED with `SKILLSYNC_NATIVE=1`."""
        text = f'x\nsee {HOME}/alice/x\n'
        for answer in ([], [0], [1, 3, 5, 7]):
            with self.subTest(answer=answer):
                with mock.patch.dict('os.environ', {linesieve.ENV: ''}), patched(FakeNative(answer=answer, probe_ok=False)):
                    self.assertIsNone(linesieve.LineSieve.create(['users'], {}))
                    self.assertEqual(leakguard.scan_texts([('docs/a.md', text)], leakguard.prepare(target=None))['status'], 'FAIL')
                with patched(FakeNative(answer=answer, probe_ok=False)):
                    with self.assertRaises(linesieve.SieveError) as raised:
                        linesieve.LineSieve.create(['users'], {linesieve.ENV: '1'})
                self.assertIn('wrong answer to a known text', str(raised.exception))
        with patched(FakeNative(raises=RuntimeError('boom'), probe_ok=False)):
            self.assertIsNone(linesieve.LineSieve.create(['users'], {}))
            with self.assertRaises(linesieve.SieveError):
                linesieve.LineSieve.create(['users'], {linesieve.ENV: '1'})

    def test_the_probe_covers_every_line_break_and_a_capital_letter(self):
        lines = linesieve._PROBE_TEXT.splitlines()
        for separator in ('\r\n', '\n', '\r', '\x0b', '\x0c', '\x1c', '\x85', '\u2028', '\u2029'):
            self.assertIn(separator, linesieve._PROBE_TEXT)
        self.assertIn('', lines)
        self.assertIn('B', lines)
        self.assertEqual(linesieve._PROBE_ANSWER, [1, 3, 5, 7, 9])

    def test_without_the_union_of_non_ascii_lines_a_folded_spelling_would_be_lost(self):
        with patched(FakeNative()):
            sieve = linesieve.LineSieve.create(['ss'], {})
        text = 'plain\nStra\u00dfe\n'
        self.assertEqual(sieve.candidates(text, text.splitlines()), [1])

    def test_required_mode_without_the_module_is_blocked_not_silent(self):
        with mock.patch.dict('os.environ', {linesieve.ENV: '1'}), patched(None):
            with self.assertRaises(leakguard.LeakguardError):
                leakguard.scan_texts([('a.md', 'x')], leakguard.prepare(target=None))



class IdentityLiteralsTests(unittest.TestCase):
    """`TermMatcher.sieve_literals`: on every ASCII line the matcher hits, one of the literals is a substring of the lowercase line."""

    VALUES = ['Aleksander Zielinski', 'xQwerty', 'Qwerty Asdfgh Zxcvb', 'kowalski', 'AB', 'Ab Cd', 'Lukasz', 'mixedCaseName', 'a-b-c-delta', 'Foo_Bar']
    SEPARATORS = [' ', '_', '-', '.', '/', '', '  ', ', ']
    SUFFIXES = ('a', 'u', 'em', 'ie')

    def matcher(self, values=None, cases=('insensitive', 'sensitive'), matches=('part', 'whole')):
        entries = [{'term': value, 'kind': 'org', 'case': case, 'match': match} for value in (values or self.VALUES) for case in cases for match in matches]
        return leakguard.TermMatcher(leakguard.parse_identity({'schema': 1, 'layer': 'x', 'terms': entries}).terms, self.SUFFIXES)

    def lines(self):
        import random
        rng = random.Random(7)
        pieces = [word for value in self.VALUES for word in leakguard.tokens(value) and [t[2] for t in leakguard.tokens(value)]]
        pieces += ['x', 'Foo', 'BAR', 'qwerty', 'QWERTY', 'asdfgh', 'delta', 'zielinski', 'the', '42']
        out = []
        for _ in range(4000):
            words = [rng.choice(pieces) for _ in range(rng.randint(1, 4))]
            words = [w.upper() if rng.random() < 0.2 else w.lower() if rng.random() < 0.3 else w for w in words]
            if rng.random() < 0.3:
                words = [w + rng.choice(self.SUFFIXES) for w in words]
            line = ''.join(w + rng.choice(self.SEPARATORS) for w in words)
            out.append(line)
        return out

    def hits_without_literal(self, matcher, literals):
        return [line for line in self.lines() if matcher.find(line) and not any(lit in line.lower() for lit in literals)]

    def test_every_hit_holds_a_literal(self):
        matcher = self.matcher()
        literals = matcher.sieve_literals()
        self.assertTrue(literals)
        hit = [line for line in self.lines() if matcher.find(line)]
        self.assertGreater(len(hit), 50, 'the generated lines must hit the matcher often enough to prove anything')
        self.assertEqual(self.hits_without_literal(matcher, literals), [])

    def test_the_check_can_fail(self):
        matcher = self.matcher()
        self.assertTrue(self.hits_without_literal(matcher, ['zzzzzz']))

    def test_a_term_without_ascii_literal_is_left_out_and_does_not_disable_the_sieve(self):
        matcher = self.matcher(['\u0416\u0443\u043a', 'kowalski'], ('insensitive',), ('part',))
        self.assertEqual(matcher.sieve_literals(), ['kowalski'])

    def test_a_folded_diacritic_term_keeps_its_ascii_literal(self):
        matcher = self.matcher(['\u0141ukasz'], ('insensitive',), ('part',))
        self.assertEqual(matcher.sieve_literals(), ['lukasz'])

    def test_no_terms_no_literals(self):
        self.assertEqual(leakguard.TermMatcher([]).sieve_literals(), [])


if __name__ == '__main__':
    unittest.main()
