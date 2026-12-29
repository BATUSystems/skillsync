"""Differential test of the masking (CORE-2700-PERFPY, K3): `common._mask_text` and `common.redact` give exactly the same text as the frozen
copy from before the speed-up (`perfpy_reference`), plus the contract of `common.secrets_scope()` (environment secrets read once per command).

`SieveMutantsAreSeen` builds keyword sieves over the frozen substitutions: the right one is equal on the corpus, every wrong one differs.

The second part (CORE-2120-RMASK, K1 / K2 / K9 f): `common.redact` and `common.redact_markdown_source` give, byte for byte, the text of the
self-contained frozen copy `redact_reference` (`perfpy_reference` above takes helpers of the product, so it would change with them).

- `FrozenImportsTest` (K9 f): the frozen copy takes nothing of the product but the allowed constants.
- `FrozenHandWrittenTest`: the hand written cases of the first part, also against the frozen copy.
- `FrozenGateRegressionsTest` (K2): the counterexamples of the `pre-implement` gates, by name.
- `FrozenCorpusToolTest`: K1 itself on small corpora (refused directories, a document that holds a test value, UTF-16, binary files).
- `FrozenCorpusTest` (K1): the text files of a corpus, as they are and with a secret of every stage injected.
- `FrozenRandomTest` (K2): random cases, many lines (Q11 (2)), long texts, HTML fields, markdown sources; at the default threshold of the
  sieve and with the threshold lowered to -1 (every string goes through the sieve).
- `SieveCountersTest` (K6a): the threshold and the path counters of `mask_sieve`, and that the floors on them can fail.

K6a: K1 and K2 count the paths of the sieve (`mask_sieve.COUNTS`) and hold floors on them: no error, at least 80% of the large strings of the
corpus finish with the sieve, every windowed stage masks something in at least 50 cases.

Step R: every search for lines of K1 and K2 is the one of the run (`linear.FINDER`): native with an installed wheel, unless `SKILLSYNC_NATIVE=0`,
else Python; `SKILLSYNC_NATIVE=1` without the wheel fails. No generator makes a lone surrogate (which would take the Python search).

`SKILLSYNC_K1_CORPUS`: directories (separated by `os.pathsep`) instead of `docs/`; each must exist and give at least one string.
`SKILLSYNC_K1_SEED` / `SKILLSYNC_K2_SEED`: other seeds; the seed is in every result line and failure.

Keys, values, tokens and addresses are composed at run time: no literal that looks like a secret stands in this file.
"""
import ast
import contextvars
import os
import random
import sys
import tempfile
import threading
import time
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import perfpy_reference as reference  # noqa: E402
import redact_reference as frozen  # noqa: E402
import test_skillsync_redact_linear as linear  # noqa: E402
from skillsync_workflow import common, mask_sieve, secret_words  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
AT = '@'
VALUE = 'Hj7' + 'kLm9' + 'Qp2w'
OTHER = 'Zx4' + 'cVb8' + 'Nm1q'
PASSWORD = 'pass' + 'word'
PASSWD = 'pass' + 'wd'
TOKEN = 'to' + 'ken'
SECRET = 'sec' + 'ret'
API_KEY = 'api' + '_key'
AUTH = 'Author' + 'ization'
BEARER = 'Bea' + 'rer'
LONG_S = '\u017f'      # IGNORECASE reads it as `s`
KELVIN = '\u212a'      # as `k`
DOTLESS = '\u0131'     # as `i`
DOTTED = '\u0130'      # as `i`
ZWSP, SOFT, BOM, RLO = '\u200b', '\u00ad', '\ufeff', '\u202e'

KEYS = [PASSWORD, PASSWD, TOKEN, SECRET, API_KEY, 'api-key', 'apikey', 'secret' + '_key', 'access' + '-key', 'private' + 'key',
        'client_' + SECRET]
SPECIAL_KEYS = [
    'pa' + LONG_S + LONG_S + 'word', 'pas' + LONG_S + 'wd', LONG_S + 'ecret', 'to' + KELVIN + 'en', 'ap' + DOTLESS + '_key',
    'ap' + DOTTED + '_' + KELVIN + 'ey', 'pr' + DOTLESS + 'vate_key', 'access_' + KELVIN + 'ey', 'PR' + DOTTED + 'VATE_KEY',
]
SPECIAL_AUTH = ['author' + DOTLESS + 'zation', 'AUTHOR' + DOTTED + 'ZATION', 'authori' + 'zat' + DOTLESS + 'on',
                'authorizat' + DOTTED + 'on']


def url(scheme='https', user='bob', value=VALUE):
    return f'{scheme}://{user}:{value}{AT}host.example.test/path'


def basic_cases():
    cases = [f'Authorization: "{VALUE}"', f'{{"Authorization": "Basic {VALUE}"}}', f"authorization='{VALUE}'", f'{{\\"Authorization\\": \\"Basic {VALUE}\\"}}',
             f'Authorization: Digest username="x", realm="r", response="{VALUE}", opaque={OTHER}', f'Authorization: Digest {VALUE}', 'Authorization: ""',
             f"Authorization: Digest username='x', response='{VALUE}', nonce='{OTHER}'"]
    for key in KEYS + SPECIAL_KEYS:
        for text in (key, key.upper(), key.title()):
            cases += [f'{text}={VALUE}', f'{text}: {VALUE}', f'"{text}": "{VALUE}"', f"'{text}' = '{VALUE} {OTHER}' tail"]
        for end in ('\n', '\r\n', '\r', '\n\n', ' \t\n  '):
            cases += [f'{key}{end}={VALUE}', f'{key}={end}{VALUE}', f'{key}{end}:{end}{VALUE}{end}next', f'{key[:3]}{end}{key[3:]}={VALUE}']
        cases += [f'{key}="{VALUE}', f'{key}="{VALUE}\\"{OTHER}" x', f'{key}="{VALUE}\\\nnext line', f'{key}={VALUE}, other={OTHER}',
                  f'{key} {VALUE}', f'{key}=', f'{key}=""', f'{key}={VALUE};{key}={OTHER}']
    for name in [AUTH, AUTH.upper(), AUTH.lower()] + SPECIAL_AUTH:
        for scheme in ('', BEARER + ' ', 'Basic ', 'DIGEST ', BEARER + '\n', 'Basic\r\n'):
            cases += [f'{name}: {scheme}{VALUE}', f'{name}={scheme}{VALUE}', f'{name}\r\n:\r\n{scheme}{VALUE}', f'{name} : {scheme}"{VALUE}"']
    for word in (BEARER, BEARER.upper(), BEARER.lower()):
        for gap in (' ', '\n', '\r\n', '\r', '\t \n'):
            cases += [f'{word}{gap}{VALUE}', f'x {word}{gap}{VALUE}, y', f'x{word}{gap}{VALUE}']
    for scheme in ('http', 'https', 'HTTPS', 'Http', 'ssh', 'ftp'):
        cases += [url(scheme), f'see {url(scheme)} and {url(scheme, value=OTHER)}', url(scheme, user='b:ob'), f'{scheme}://host/{VALUE}',
                  f'{scheme}://bob{AT}host', f'{scheme}://bob:{VALUE}\n{AT}host']
    for short in ('pat', 'pwd', 'PAT', 'DB_PWD', 'githubPat', 'GITHUB_PAT_RO'):
        cases += [f'{short}={VALUE}', f'"{short}": "{VALUE}"', f'{short}: {VALUE}', f'{short}= {PASSWORD}={OTHER}']
    for mark in (ZWSP, SOFT, BOM, RLO):
        cases += [f'pass{mark}word={VALUE}', f'{TOKEN}{mark}={VALUE}', f'{AUTH[:4]}{mark}{AUTH[4:]}: {VALUE}', f'{BEARER[:3]}{mark}{BEARER[3:]} {VALUE}',
                  f'https:{mark}//bob:{VALUE}{AT}host.example.test', f'zażółć{mark} gęślą', f'{mark}{PASSWORD}={VALUE[:4]}{mark}{VALUE[4:]}']
    cases += [
        '', ' ', 'plain text without anything', 'Zażółć gęślą jaźń: hasło = żółw', 'a = 1: b', f'https://host/a?x=1&{TOKEN}={VALUE}',
        f'{TOKEN} and {SECRET} without a delimiter', f'key={VALUE}', f'monkey: {VALUE}', 'author: Jan', f'passw={VALUE}',
        f'{url()} {AUTH}: {BEARER} {VALUE} {PASSWORD}={OTHER}', f'{AUTH}: {url()}', f'{PASSWORD}={url()}', f'{BEARER} {url()}',
        f'{PASSWORD}={BEARER} {VALUE}', f'{TOKEN}={AUTH}={VALUE}',
    ]
    return cases


def structured_cases():
    return [
        {PASSWORD: VALUE, 'note': f'{TOKEN}={VALUE}', 'list': [url(), (f'{BEARER} {VALUE}', 7, None, True)]},
        {f'{TOKEN}={VALUE}': f'{SECRET}: {VALUE}'},
        {'html': f'<p id="x">{TOKEN[:2]}<strong>{TOKEN[2:]}</strong>={VALUE}</p><h2 id="y">{url()}</h2>'},
        {'titleHtml': f'<a href="{url()}">{AUTH}: {BEARER} {VALUE}</a><br>{PASSWORD}\n<br>={VALUE}', 'moreHtml': f'<li>{BEARER}</li><li>{VALUE}</li>'},
        {'items': [{'bodyHtml': f'<p>&quot;{SECRET}&quot;: &quot;{VALUE}&quot;</p><p>pass{ZWSP}word={VALUE}</p>'}]},
    ]


def random_texts(seed=2700, count=6000):
    rng = random.Random(seed)
    pieces = (KEYS + SPECIAL_KEYS + SPECIAL_AUTH + [AUTH, AUTH.upper(), BEARER, BEARER.lower(), 'Basic', 'pat', 'pwd', 'DB_PWD'])
    glue = ['=', ':', '"', "'", ' ', ' ', '\n', '\r\n', '\r', '\t', ',', ';', '\\', AT, '/', '//', '://', 'http', 'https', 'HTTPS', '.', '-', '_',
            VALUE, OTHER, 'x', 'user', 'zażółć', ZWSP, SOFT, '[', ']', '{', '}', LONG_S, KELVIN, DOTLESS, DOTTED]
    texts = []
    for _ in range(count):
        texts.append(''.join(rng.choice(pieces) if rng.random() < 0.25 else rng.choice(glue) for _ in range(rng.randrange(1, 18))))
    # well-formed shapes with random delimiters, so that each substitution meets many real hits
    for _ in range(count // 3):
        gap = rng.choice(['', ' ', '\n', '\r\n', '\r', ' \n '])
        quote = rng.choice(['', '"', "'"])
        head = rng.choice(KEYS + SPECIAL_KEYS + [AUTH] + SPECIAL_AUTH)
        shape = rng.choice([f'{head}{gap}{rng.choice(":=")}{gap}{quote}{VALUE}{quote}', f'{BEARER}{gap or " "}{VALUE}',
                            url(rng.choice(['http', 'https']))])
        texts.append(rng.choice(glue) + shape + rng.choice(glue))
    return texts


def corpus():
    return basic_cases() + random_texts()


def repository_texts():
    """The text files of the product, the documents and the library: real prose and code."""
    found = []
    for base in ('skillsync_workflow', 'docs', 'library', 'tests'):
        for directory, dirs, names in os.walk(ROOT / base):
            dirs[:] = sorted(name for name in dirs if name not in ('__pycache__', 'node_modules'))
            for name in sorted(names):
                if name.endswith(('.py', '.md', '.yaml', '.yml', '.json', '.js', '.html', '.txt', '.toml')):
                    path = Path(directory, name)
                    found.append((path.relative_to(ROOT).as_posix(), common.decode_text(path.read_bytes())))
    return found


def environment():
    """A clean environment holding only the given secrets."""
    return mock.patch.dict(os.environ, {
        'DIFF_' + 'TOKEN': VALUE,
        'DIFF_' + 'SECRET': 'line-one-' + OTHER + '\nline-two-' + OTHER,
        'DIFF_' + 'PASSWORD': 'with ' + TOKEN + ' inside ' + OTHER,
        'DIFF_API_' + 'KEY': 'http://' + OTHER,
        'DIFF_SHORT_' + 'TOKEN': 'abc',
        'DIFF_PLAIN': 'not-secret-' + VALUE[::-1],
    }, clear=True)


class MaskDifferentialTest(unittest.TestCase):
    maxDiff = 2000

    def assert_same_masking(self, texts, secrets):
        changed = 0
        for text in texts:
            expected = reference.mask_text(text, secrets)
            actual = common._mask_text(text, secrets)
            if actual != expected:
                self.fail(f'_mask_text differs on {text!r}: product {actual!r}, reference {expected!r}')
            changed += expected != text
        return changed

    def test_hand_written_cases_without_environment_secrets(self):
        cases = basic_cases()
        self.assertGreater(self.assert_same_masking(cases, []), len(cases) // 2)

    def test_hand_written_and_random_cases_with_environment_secrets(self):
        with environment():
            secrets = common._environment_secrets()
        self.assertEqual(len(secrets), 5)   # four values, plus the CRLF variant of the multi-line one
        extra = [f'a {secret} b' for secret in secrets] + [f'{PASSWORD}={secret}' for secret in secrets]
        self.assertGreater(self.assert_same_masking(corpus() + extra, secrets), 2000)   # secrets-guard: no values (the fixtures of environment() only, in a clean module)

    def test_random_cases_without_environment_secrets(self):
        self.assertGreater(self.assert_same_masking(random_texts(seed=3), []), 1500)

    def test_the_files_of_the_repository_whole_and_line_by_line(self):
        files = repository_texts()
        self.assertGreater(len(files), 200)
        changed = 0
        for name, text in files:
            expected = reference.mask_text(text, [])
            self.assertTrue(common._mask_text(text, []) == expected, name)
            changed += expected != text
        self.assertGreater(changed, 10)
        lines = [line for _, text in files[::5] for line in text.splitlines(keepends=True)]
        self.assert_same_masking(lines, [])

    def test_the_special_letters_are_masked_today(self):
        """The corpus is not vacuous for the letters a `lower()` sieve or a sieve word with `i` would lose."""
        for head in SPECIAL_KEYS + SPECIAL_AUTH:
            with self.subTest(head=ascii(head)):
                self.assertNotIn(VALUE, common._mask_text(f'{head}={VALUE}', []))
        self.assertNotIn(VALUE, common._mask_text(f'{TOKEN}\r\n=\r\n{VALUE}', []))
        self.assertNotIn(VALUE, common._mask_text(f'{BEARER}\n{VALUE}', []))
        for scheme in ('HTTPS', 'https'):   # MASK-CASE: the scheme in any case
            self.assertNotIn(VALUE, common._mask_text(url(scheme), []))


class RedactDifferentialTest(unittest.TestCase):
    maxDiff = 2000

    def assert_same_redaction(self, value):
        secrets = common._environment_secrets()
        expected = reference.redact(value, secrets)
        actual = common.redact(value)
        if actual != expected:
            self.fail(f'redact differs on {value!r}: product {actual!r}, reference {expected!r}')
        return expected != value

    def test_strings(self):
        with environment():
            changed = sum(self.assert_same_redaction(text) for text in corpus())
        self.assertGreater(changed, 2000)

    def test_structures_and_html_fields(self):
        with environment():
            for value in structured_cases():
                with self.subTest(value=ascii(value)[:80]):
                    self.assertTrue(self.assert_same_redaction(value))
                    self.assertNotIn(VALUE, str(common.redact(value)))

    def test_a_secret_behind_format_characters_is_masked(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            for mark in (ZWSP, SOFT, BOM, RLO):
                for text in (f'pass{mark}word={VALUE}', f'{AUTH[:4]}{mark}{AUTH[4:]}: {VALUE}', f'{BEARER[:3]}{mark}{BEARER[3:]} {VALUE}',
                             f'https:{mark}//bob:{VALUE}{AT}host.example.test'):
                    with self.subTest(text=ascii(text)):
                        self.assertNotIn(VALUE, common.redact(text))

    def test_a_secret_set_during_the_life_of_the_process_is_masked_at_the_next_call(self):
        """K3, the long running server: outside a scope every call of `redact` reads the environment."""
        later = 'late' + OTHER
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(common.redact(f'a {later} b'), f'a {later} b')
            os.environ['LATE_' + 'TOKEN'] = later
            self.assertEqual(common.redact(f'a {later} b'), 'a [REDACTED] b')
            del os.environ['LATE_' + 'TOKEN']
            self.assertEqual(common.redact(f'a {later} b'), f'a {later} b')


def sieved(text, secrets, fold=str.casefold, delimiters=':=', author='author', bearer='bearer', words=('passw', TOKEN, SECRET, 'key'),
           marks=('://', AT), per_line=False):
    """The frozen substitutions behind the keyword sieves of the plan; every parameter is a way to get a sieve wrong."""
    def substitutions(part):
        if all(mark in part for mark in marks):
            part = reference.URL_CREDENTIALS.sub(r'\1[REDACTED]@', part)
        if any(mark in part for mark in delimiters) and author in fold(part):
            part = reference.AUTHORIZATION_DIGEST.sub(r'\1[REDACTED]', part)
            part = reference.AUTHORIZATION.sub(r'\1[REDACTED]', part)
        if bearer in fold(part):
            part = reference.BEARER.sub(r'\1[REDACTED]', part)
        if any(mark in part for mark in delimiters) and any(word in fold(part) for word in words):
            part = reference.SECRET_KEY_VALUE.sub(reference.mask_value, part)
        return part

    for secret in secrets:
        text = text.replace(secret, '[REDACTED]')
    text = ''.join(substitutions(line) for line in text.splitlines(keepends=True)) if per_line else substitutions(text)
    return reference.mask_short_pairs(text)


class SieveMutantsAreSeen(unittest.TestCase):
    """Proof that the comparison can fail, and that the sieves of the plan are sufficient on this corpus."""

    @classmethod
    def setUpClass(cls):
        cls.expected = [(text, reference.mask_text(text, [])) for text in basic_cases() + random_texts()]

    def differences(self, mask):
        return sum(mask(text, []) != expected for text, expected in self.expected)

    def test_the_sieves_of_the_plan_change_nothing(self):
        self.assertEqual(self.differences(sieved), 0)

    def test_every_wrong_sieve_differs(self):
        wrong = {
            'lower instead of casefold': dict(fold=str.lower),
            'no folding at all': dict(fold=str),
            'a sieve word with the letter i': dict(author='authoriz'),
            'only `=` as a delimiter': dict(delimiters='='),
            'only `:` as a delimiter': dict(delimiters=':'),
            'sieve and substitution line by line': dict(per_line=True),
            'bearer in the letters as written': dict(bearer='Bearer', fold=str),
            'no `key` among the words': dict(words=('passw', TOKEN, SECRET)),
            'a URL sieve for https only': dict(marks=('https://', AT)),
        }
        for name, change in wrong.items():
            with self.subTest(mutant=name):
                self.assertGreater(self.differences(lambda text, secrets, change=change: sieved(text, secrets, **change)), 0)

    def test_the_patterns_behind_the_sieves_are_the_ones_the_sieves_were_written_for(self):
        """A sieve states what every match of its pattern holds. A changed pattern fails here: check its sieve in the stages of `common._run_stages`,
        extend the corpus, then change the reference."""
        for name in ('URL_CREDENTIALS', 'AUTHORIZATION', 'AUTHORIZATION_DIGEST', 'BEARER', 'SECRET_KEY_VALUE'):
            with self.subTest(pattern=name):
                product, frozen = getattr(common, '_' + name), getattr(reference, name)
                self.assertEqual((product.pattern, product.flags), (frozen.pattern, frozen.flags))

    def test_the_comparison_of_the_product_fails_when_a_substitution_of_the_reference_is_weakened(self):
        """The product against a weakened reference: each of the four substitutions (and the short pairs) is seen by the comparison."""
        never = mock.Mock(sub=lambda replacement, text: text)
        for name in ('URL_CREDENTIALS', 'AUTHORIZATION', 'AUTHORIZATION_DIGEST', 'BEARER', 'SECRET_KEY_VALUE'):
            with self.subTest(removed=name), mock.patch.object(reference, name, never):
                self.assertTrue(any(common._mask_text(text, []) != reference.mask_text(text, []) for text, _ in self.expected))
        with mock.patch.object(reference, 'mask_short_pairs', lambda text: text):
            self.assertTrue(any(common._mask_text(text, []) != reference.mask_text(text, []) for text, _ in self.expected))
        with mock.patch.object(reference, 'BEARER', mock.Mock(sub=lambda replacement, text: (
                text if reference.re.match(r'(?i)\bbearer', text) is None else common._BEARER.sub(replacement, text)))):
            self.assertTrue(any(common._mask_text(text, []) != reference.mask_text(text, []) for text, _ in self.expected))


class SecretsScopeTest(unittest.TestCase):
    """Contract of `common.secrets_scope()`: `masking_secrets` (so `redact`) gives the environment secrets read at entry; only a direct call of
    `_environment_secrets` reads them fresh inside."""

    EARLY = 'early' + VALUE
    LATE = 'late' + OTHER

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def set_early(self):
        os.environ['EARLY_' + 'TOKEN'] = self.EARLY

    def set_late(self):
        os.environ['LATE_' + 'TOKEN'] = self.LATE

    def masked(self, secret):
        shown = common.redact(f'a {secret} b')
        self.assertIn(shown, (f'a {secret} b', 'a [REDACTED] b'))
        return shown == 'a [REDACTED] b'

    def test_the_list_of_entry_is_used_inside(self):
        self.set_early()
        with common.secrets_scope():
            self.set_late()
            self.assertTrue(self.masked(self.EARLY))
            self.assertFalse(self.masked(self.LATE))
            del os.environ['EARLY_' + 'TOKEN']
            self.assertTrue(self.masked(self.EARLY))
            self.assertEqual(common.redact({'k': [self.EARLY]}), {'k': ['[REDACTED]']})

    def test_an_empty_list_of_entry_is_a_list_too(self):
        with common.secrets_scope():
            self.set_late()
            self.assertFalse(self.masked(self.LATE))
        self.assertTrue(self.masked(self.LATE))

    def test_environment_secrets_still_reads_fresh_inside(self):
        with common.secrets_scope():
            self.assertFalse(self.LATE in common._environment_secrets(), 'the late secret is not listed yet')
            self.set_late()
            self.assertTrue(self.LATE in common._environment_secrets(), 'the late secret is listed')

    def test_after_the_exit_redact_reads_fresh(self):
        self.set_early()
        with common.secrets_scope():
            self.assertTrue(self.masked(self.EARLY))
        self.set_late()
        del os.environ['EARLY_' + 'TOKEN']
        self.assertTrue(self.masked(self.LATE))
        self.assertFalse(self.masked(self.EARLY))

    def test_after_an_exception_redact_reads_fresh_and_the_exception_goes_on(self):
        with self.assertRaises(KeyError):
            with common.secrets_scope():
                raise KeyError('boom')
        self.set_late()
        self.assertTrue(self.masked(self.LATE))

    def test_a_second_scope_reads_the_environment_again(self):
        with common.secrets_scope():
            self.assertFalse(self.masked(self.LATE))
        self.set_late()
        with common.secrets_scope():
            self.assertTrue(self.masked(self.LATE))

    def test_a_new_thread_inside_the_scope_reads_fresh(self):
        results, errors = [], []

        def work():
            try:
                results.append(common.redact(f'a {self.LATE} b'))
            except BaseException as error:   # handed to the test thread
                errors.append(error)

        with common.secrets_scope():
            self.set_late()
            thread = threading.Thread(target=work)
            thread.start()
            thread.join(30)
            self.assertFalse(self.masked(self.LATE))
        self.assertEqual((errors, results), ([], ['a [REDACTED] b']))

    def test_a_thread_that_inherits_the_context_reads_fresh(self):
        """What `-X thread_inherit_context` and the free-threaded build do by themselves, done here by hand."""
        results = []
        with common.secrets_scope():
            self.set_late()
            context = contextvars.copy_context()
            thread = threading.Thread(target=context.run, args=(lambda: results.append(common.redact(f'a {self.LATE} b')),))
            thread.start()
            thread.join(30)
        self.assertEqual(results, ['a [REDACTED] b'])

    def test_a_context_copied_inside_reads_fresh_after_the_exit(self):
        with common.secrets_scope():
            context = contextvars.copy_context()
        self.set_late()
        self.assertEqual(context.run(common.redact, f'a {self.LATE} b'), 'a [REDACTED] b')

    def test_the_outer_scope_goes_on_after_the_inner_one(self):
        with common.secrets_scope():
            self.set_late()
            with common.secrets_scope():
                self.assertTrue(self.masked(self.LATE))
            self.assertFalse(self.masked(self.LATE))

    def test_scopes_closed_out_of_order_do_not_stay_open(self):
        # the out-of-order exit leaves the closed (dead) scope of `first` in the variable; put it back for the tests of the same process
        self.addCleanup(common._SECRETS_SCOPE.reset, common._SECRETS_SCOPE.set(None))
        first, second = common.secrets_scope(), common.secrets_scope()
        first.__enter__()
        second.__enter__()
        first.__exit__(None, None, None)
        second.__exit__(None, None, None)
        self.set_late()
        self.assertTrue(self.masked(self.LATE))

    def test_pattern_masking_works_inside(self):
        with common.secrets_scope():
            for text in (f'{TOKEN}={VALUE}', f'{BEARER} {VALUE}', url(), f'pass{ZWSP}word={VALUE}'):
                self.assertNotIn(VALUE, common.redact(text))


# =========================================================================== CORE-2120-RMASK: the frozen copy of `redact`

PRODUCT_ROOT = Path(common.__file__).resolve().parents[1]
K1_CORPUS_VARIABLE = 'SKILLSYNC_K1_CORPUS'
K1_SEED = int(os.environ.get('SKILLSYNC_K1_SEED', '21201'))
K2_SEED = int(os.environ.get('SKILLSYNC_K2_SEED', '21202'))
MASK = '[REDACTED]'

# --------------------------------------------------------------------------- secrets, composed at run time

F0_VALUE = 'Qv7' + 'nRt2' + 'Kp9x' + 'Lm4s'
F0_ENV_PLAIN = 'env' + F0_VALUE[::-1]
F0_ENV_LONGER = F0_ENV_PLAIN + 'Tail' + '55'                  # holds the plain one
F0_ENV_OVERLAP = F0_ENV_PLAIN[-8:] + 'Over' + 'lap77'         # overlaps the plain one
F0_ENV_LINES = 'first-' + F0_VALUE + '\nsecond-' + F0_VALUE   # the CRLF variant comes with it
F0_ENV_HIDDEN = 'zw' + F0_VALUE[:8] + '\u200b' + F0_VALUE[8:]
F0_ENV_HIDDEN_PLAIN = 'zw' + F0_VALUE                          # its form without the hidden character is a secret too (MASK-TESTENV)
F0_ENV_MARKS = 'mk_' + F0_VALUE[:6] + '*' + F0_VALUE[6:] + '<x>'   # a secret that holds marks of its own
F0_ENV_SHORT_FORM = 'q*_~`<>_*z'                               # its search form is too short to be looked for
F0_ENVIRONMENT = {
    'F0_MARKS_' + 'TOKEN': F0_ENV_MARKS, 'F0_FORM_' + 'TOKEN': F0_ENV_SHORT_FORM,
    'F0_' + 'TOKEN': F0_ENV_PLAIN, 'F0_LONG_' + 'TOKEN': F0_ENV_LONGER, 'F0_OVER_' + 'SECRET': F0_ENV_OVERLAP,
    'F0_LINES_' + 'SECRET': F0_ENV_LINES, 'F0_HIDDEN_' + 'PASSWORD': F0_ENV_HIDDEN, 'F0_PLAIN': 'not-secret-' + F0_VALUE,
}
# secrets that are a mask or a part of one: a second pass of the replacement of the secrets would change the text
F0_MASK_ENVIRONMENT = {'F0_A_' + 'TOKEN': 'REDACTED', 'F0_B_' + 'TOKEN': 'EDACTED]', 'F0_C_' + 'TOKEN': F0_ENV_PLAIN}

_ALNUM = 'Ab3Cd5Ef7Gh9Jk2Mn4Pq6Rs8Tu1Vw0Xy'
_UPPER = 'Q7W3E9R5T1Y8U2I6'
# one entry per literal of the token shapes: written here, not read from the product (a test compares the keys with the frozen list)
F0_TOKENS = {
    **{'gh' + letter + '_': 'gh' + letter + '_' + _ALNUM[:20] for letter in 'pousr'},
    'github' + '_pat_': 'github' + '_pat_' + _ALNUM[:22],
    'gl' + 'pat-': 'gl' + 'pat-' + _ALNUM[:20],
    **{'xo' + 'x' + letter + '-': 'xo' + 'x' + letter + '-' + _ALNUM[:14] for letter in 'abprs'},
    **{'sk' + '-' + kind + '-': 'sk' + '-' + kind + '-' + _ALNUM[:16] for kind in ('ant', 'proj', 'svcacct')},
    'sk' + '-': 'sk' + '-' + _ALNUM[:24],
    'k_' + 'live_': 's' + 'k_' + 'live_' + _ALNUM[:12],
    'k_' + 'test_': 'r' + 'k_' + 'test_' + _ALNUM[:12],
    'AK' + 'IA': 'AK' + 'IA' + _UPPER,
    'AS' + 'IA': 'AS' + 'IA' + _UPPER,
    'AI' + 'za': 'AI' + 'za' + _ALNUM + 'abc',
    'np' + 'm_': 'np' + 'm_' + _ALNUM + 'abcd',
    'ey' + 'J': 'ey' + 'J' + _ALNUM[:10] + '.' + _ALNUM[10:22] + '.' + _ALNUM[2:10],
    'hooks.' + 'slack.com/services/': 'hooks.' + 'slack.com/services/' + 'T0AB12/B0CD34/' + _ALNUM[:12],
}
F0_TOKEN_NAMES = sorted(F0_TOKENS)
# bodies long enough to be masked when the token is glued to a letter or a digit before it (MASK-GAPS)
F0_LONG_TOKENS = [*('gh' + letter + '_' + _ALNUM + 'abcd' for letter in 'pousr'), 'github' + '_pat_' + _ALNUM[:22] + '_' + _ALNUM, 'gl' + 'pat-' + _ALNUM[:20]]
GLUED_TO = ['x', 'x3', '7', 'A', 'ż', '\\033', '\\e', '\\a', '\\012', '\\n', '\\u0027', '%20', '\\', '_', '']
HEADER_QUOTES = ['"', "'", '\\"', "\\'", '\\\\"']               # also the quotes of serialized JSON
F0_KEYS = ['pass' + 'word', 'pass' + 'wd', 'to' + 'ken', 'sec' + 'ret', 'api' + '_key', 'api' + '-key', 'api' + 'key', 'secret' + '_key',
           'secret' + 'key', 'access' + '-key', 'private' + '_key', 'client_' + 'sec' + 'ret']
F0_SHORT = ['pat', 'pwd', 'PAT', 'DB_PWD', 'githubPat', 'GITHUB_PAT_RO', 'azure-pat', 'ADOPat']
F0_AUTH = 'Author' + 'ization'
F0_BEARER = 'Bea' + 'rer'
F0_BEGIN = '-----BEGIN ' + 'RSA PRIVATE ' + 'KEY-----'
F0_END = '-----END ' + 'RSA PRIVATE ' + 'KEY-----'
MARKS = ['`', '*', '_', '~', '<', '>']
GAPS = MARKS + ['**', '__', '~~', ' ', '\n', '\r\n', '\n> ', '\n>> ', '\t', '\xa0', '\u2028', '\u200b', '\u00ad', '\u034f', '\ufe0f']
CSI_STARTS = ['\x1b', '\\x1b', '\\x1B', '\\u001b', '\\u001B', '\\033', '\\e']
HIDDEN = ['\u200b', '\u00ad', '\ufeff', '\u202e', '\u034f', '\u115f', '\ufe0f', '\U000e0101', '\U000e0041', '\u2065']
BREAKS = ['\n', '\n', '\n', '\r\n', '\r\n', '\r', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\x85', '\u2028', '\u2029']


def f0_url(rng):
    return rng.choice(['http', 'https', 'HTTPS']) + '://bob:' + F0_VALUE + '@' + 'host.example.test/p'


def f0_quote(rng):
    return rng.choice(['', '"', "'"])


def digest_parameters(rng, value):
    """`username="x", response="<value>"`: the parameters of a `Digest` header, the value in any place, quoted (in double or single quotes) or not; in some the
    last closing quote is missing (MASK-TESTENV)."""
    quote = rng.choice(['"', '"', '\\"', "'", "\\'", ''])
    parts = ['username=' + quote + 'x' + quote, 'realm = ' + quote + 'r' + quote, 'qop=auth', 'response=' + quote + value + quote]
    rng.shuffle(parts)
    if quote and rng.random() < 0.2:
        parts[-1] = parts[-1].removesuffix(quote)
    return rng.choice([', ', ',', ' , ', ',\n ']).join(parts)


def stage_forms(rng, token_name):
    """`[(stage, text, hidden_part)]`: one secret of every stage of the masking, with the part that must not be shown."""
    quote = f0_quote(rng)
    end = rng.choice(['\n', '\r\n', '\x0c'])
    value = F0_VALUE
    return [
        ('environment', 'see ' + rng.choice([F0_ENV_PLAIN, F0_ENV_LONGER, F0_ENV_PLAIN + F0_ENV_OVERLAP[8:]]) + ' here', F0_ENV_PLAIN),
        ('environment hidden', 'see ' + F0_ENV_HIDDEN_PLAIN + ' here', F0_ENV_HIDDEN_PLAIN),
        ('environment lines', F0_ENV_LINES.replace('\n', rng.choice(['\n', '\r\n'])), 'second-' + F0_VALUE),
        ('url', 'at ' + f0_url(rng), value),
        ('token', 'x ' + F0_TOKENS[token_name] + ' y', F0_TOKENS[token_name]),
        ('private key', F0_BEGIN + end + value + end + value[::-1] + end + F0_END, value[::-1]),
        ('authorization', F0_AUTH + ':' + end + rng.choice(['', 'Basic ', 'Digest ', F0_BEARER + ' ']) + value, value),
        ('authorization in quotes', '{"' + F0_AUTH + '": "' + rng.choice(['', 'Basic ', 'digest ', F0_BEARER + ' ']) + value + '"}', value),
        ('authorization digest', F0_AUTH + ': Digest ' + digest_parameters(rng, value), value),
        ('glued token', 'see x3' + F0_LONG_TOKENS[rng.randrange(len(F0_LONG_TOKENS))] + ' y', _ALNUM[:20]),
        ('bearer', F0_BEARER + rng.choice([' ', '\n', '\r\n', '\x0c']) + value, value),
        ('key value', rng.choice(F0_KEYS) + quote + end + rng.choice(['=', ':']) + rng.choice([' ', end]) + quote + value + quote, value),
        ('short pair', rng.choice(['pat=', 'DB_PWD=', 'githubPat: ', 'GITHUB_PAT_RO:']) + quote + value + quote, value),
    ]


def shown_form(text):
    """What is left of `text` without marks, white space and hidden characters: written here, to see that a split secret is gone."""
    for mark in MARKS + HIDDEN:
        text = text.replace(mark, '')
    return ''.join(text.split())


def split_at(rng, secret, gap, parts=1):
    for at in sorted(rng.sample(range(1, len(secret)), parts), reverse=True):
        secret = secret[:at] + gap + secret[at:]
    return secret


def split_forms(rng):
    """`[(gap, text)]`: the environment secret split once by every mark, a hidden character, a line end and the prefix of a quoted line."""
    return [(gap, 'see ' + split_at(rng, F0_ENV_PLAIN, gap) + ' here') for gap in MARKS + ['\u200b', '\u034f', '\n', '\n> ']]


def clean_environment(values=F0_ENVIRONMENT):
    """A clean environment with the given secrets and a machine config that does not exist (the real one is not read)."""
    absent = os.path.join(tempfile.gettempdir(), 'skillsync-f0-absent-config', 'config.yaml')
    return mock.patch.dict(os.environ, {**values, 'SKILLSYNC_CONFIG': absent}, clear=True)


# --------------------------------------------------------------------------- the sieve of the masking (F3): its threshold and path counters

# the stages that run on windows (spec, P2 pkt 4); the shapes from the frozen list
WINDOWED_STAGES = ('url', *('shape:' + literals[0] for literals, _pattern in frozen.TOKEN_SHAPES),
                   'authorization', 'bearer', 'key-value', 'short-pairs')
SIEVE_PATHS = frozenset({'sieve', 'short', 'full:letters', 'full:csi', 'full:catalogue', 'full:digest', 'full:fuse'})
SIEVE_FLOOR = 50        # the least number of cases per windowed stage (K6a)
SIEVE_SHARE = 0.8       # the least share of the large strings of the corpus that finish with the sieve (K6a)


def sieve_threshold(value):
    return mock.patch.object(mask_sieve, 'THRESHOLD', value)


def sieve_counting():
    """A fresh counter in `mask_sieve.COUNTS` for the block."""
    return mock.patch.object(mask_sieve, 'COUNTS', Counter())


class PathTally:
    """What the counters said, added up case by case: `paths` and `errors` count calls, `stages` counts cases."""

    def __init__(self):
        self.paths, self.stages, self.errors, self.finders, self.unknown = Counter(), Counter(), Counter(), Counter(), set()

    def take(self, counts):
        """Adds the counter of one case and empties it."""
        stages = set()
        for (kind, name), number in counts.items():
            if kind == 'stage':
                stages.add(name)
            elif kind == 'path':
                self.paths[name] += number
            elif kind == 'error':
                self.errors[name] += number
            elif kind == 'finder':
                self.finders[name] += number
            else:
                self.unknown.add(kind)
        self.stages.update(stages)
        counts.clear()

    def large(self):
        return sum(number for name, number in self.paths.items() if name != 'short')

    def share(self):
        return self.paths['sieve'] / self.large() if self.large() else 0.0

    def missing_stages(self, floor=SIEVE_FLOOR):
        return {stage: self.stages[stage] for stage in WINDOWED_STAGES if self.stages[stage] < floor}

    def refused(self):
        """What no run may show: an error of the sieve, a counter or a path or a stage that the contract does not name, a search for lines of
        the other variant than the one of the run (`linear.FINDER`) or a sieve that finished without one."""
        other = set(self.finders) - {linear.FINDER} or (self.paths['sieve'] and not self.finders[linear.FINDER])
        return {key: value for key, value in (('errors', dict(self.errors)), ('counters', self.unknown),
                                              ('finders', dict(self.finders, expected=linear.FINDER) if other else None),
                                              ('paths', set(self.paths) - SIEVE_PATHS),
                                              ('stages', set(self.stages) - set(WINDOWED_STAGES))) if value}

    def __str__(self):
        return f'paths {dict(self.paths)}, stages {({stage: self.stages[stage] for stage in WINDOWED_STAGES})}, errors {dict(self.errors)}, finders {dict(self.finders)}'


def first_difference(left, right):
    return next((at for at, pair in enumerate(zip(left, right)) if pair[0] != pair[1]), min(len(left), len(right)))


def shrink(text, differs):
    """A shorter text for which `differs` still holds (delta debugging over pieces of the text)."""
    size = max(len(text) // 2, 1)
    while True:
        at, removed = 0, False
        while at < len(text):
            shorter = text[:at] + text[at + size:]
            if differs(shorter):
                text, removed = shorter, True
            else:
                at += size
        if size == 1 and not removed:
            return text
        if not removed:
            size = max(size // 2, 1)


# --------------------------------------------------------------------------- the imports of the frozen copy


class FrozenImportsTest(unittest.TestCase):
    """K9 (f): a reference that takes a helper of the product would change with the product."""

    STANDARD = frozenset({'html', 're', 'unicodedata'})
    ALLOWED = frozenset({'SECRET_MIN_LENGTH'})   # the test holds its own list: widening the list of the module is not enough

    def test_the_reference_imports_only_the_allowed_names(self):
        self.assertLessEqual(frozen.ALLOWED_PRODUCT_IMPORTS, self.ALLOWED)
        tree = ast.parse(Path(frozen.__file__).read_text(encoding='utf-8'))
        refused = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                refused += [f'line {node.lineno}: import {alias.name}' for alias in node.names if alias.name not in self.STANDARD]
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ''
                product = not node.level and module.split('.')[0] == 'skillsync_workflow'
                refused += [f'line {node.lineno}: from {"." * node.level}{module} import {alias.name}' for alias in node.names
                            if not (product and alias.name in self.ALLOWED)]
            elif isinstance(node, ast.Name) and node.id in ('__import__', 'importlib', 'eval', 'exec', 'globals'):
                refused.append(f'line {node.lineno}: {node.id}')
        self.assertEqual(refused, [], 'the frozen reference takes more than the allowed constants')


# --------------------------------------------------------------------------- K1: the corpus


def corpus_files(directory, skipped):
    """`(path, text)` of every file under `directory` that reads as text: no NUL byte, or UTF-16 with a byte order mark (decoded as the
    product decodes it). Every other file is counted in `skipped` by the reason."""
    for folder, folders, names in os.walk(directory):
        folders[:] = sorted(name for name in folders if name not in ('.git', '__pycache__', 'node_modules'))
        for name in sorted(names):
            path = Path(folder, name)
            try:
                data = path.read_bytes()
            except OSError:
                skipped['unreadable'] += 1
                continue
            if not data:
                skipped['empty'] += 1
            elif b'\x00' in data and data[:2] not in (b'\xff\xfe', b'\xfe\xff'):
                skipped['binary'] += 1
            else:
                yield path, common.decode_text(data)


def sieve_forms(rng, token_name):
    """The forms of `stage_forms` without the scheme `Digest` (which may turn the sieve off), and one token of every shape. A word follows
    each form: a match that ends where its window ends sends the whole text to the full pass (the safety net of P2 pkt 7)."""
    forms = [form for form in stage_forms(rng, token_name) if 'digest' not in form[1].casefold()]
    forms.append(('authorization basic', F0_AUTH + ': Basic ' + F0_VALUE, F0_VALUE))   # in every document: the two above may draw `Digest`
    for literals, _pattern in frozen.TOKEN_SHAPES:
        token = F0_TOKENS[rng.choice(literals)]
        forms.append(('shape ' + literals[0], 'x ' + token, token))
    return [(stage, form + ' y', hidden) for stage, form, hidden in forms]


class FrozenCorpusTest(unittest.TestCase):
    """K1. A failure names the file and the place, never the text (a corpus outside the repository may hold real data)."""

    def assert_same(self, secrets, text, where):
        expected = frozen.redact(text, secrets)
        actual = common.redact(text)
        if actual != expected:
            self.fail(f'redact differs from the frozen copy: {where}, seed {K1_SEED}, first difference at character '
                      f'{first_difference(actual, expected)} of the result (lengths {len(actual)} and {len(expected)})')
        return expected

    def assert_same_source(self, secrets, text, where):
        expected = frozen.redact_markdown_source(text, secrets)
        actual = common.redact_markdown_source(text)
        if actual != expected:
            self.fail(f'redact_markdown_source differs from the frozen copy: {where}, seed {K1_SEED}, first difference at character '
                      f'{first_difference(actual, expected)} of the result (lengths {len(actual)} and {len(expected)})')
        return expected

    def test_a_secret_split_by_every_mark_is_masked_and_the_same(self):
        rng = random.Random(K1_SEED)
        with clean_environment(), linear.the_variant():
            secrets = common._environment_secrets()
            for gap, text in split_forms(rng):
                with self.subTest(gap=ascii(gap)):
                    for shown in (text, '# title\n\n' + text + '\n'):
                        self.assertNotIn(F0_ENV_PLAIN, shown_form(self.assert_same_source(secrets, shown, f'split by {gap!a}')))   # secrets-guard: no values (fixtures of clean_environment, positions and lengths)

    def test_every_token_literal_of_the_reference_has_a_form(self):
        literals = {literal for names, _pattern in frozen.TOKEN_SHAPES for literal in names}
        self.assertEqual(literals, set(F0_TOKENS))

    def test_every_stage_form_alone_is_masked_and_the_same(self):
        rng = random.Random(K1_SEED)
        with clean_environment(), linear.the_variant():
            secrets = common._environment_secrets()
            for name in F0_TOKEN_NAMES:
                for stage, text, hidden in stage_forms(rng, name):
                    with self.subTest(stage=stage, token=name if stage == 'token' else ''):
                        for shown in (text, text + '\n', 'zażółć\n' + text):
                            self.assertNotIn(hidden, self.assert_same(secrets, shown, f'{stage}/{name}'))   # secrets-guard: no values (fixtures of clean_environment, positions and lengths)
                            self.assertNotIn(hidden, self.assert_same_source(secrets, shown, f'{stage}/{name}'))   # secrets-guard: no values (fixtures of clean_environment, positions and lengths)

    def test_split_secrets_and_every_stage_form_with_the_sieve(self):
        """The two tests above with every string through the sieve."""
        with sieve_threshold(-1), sieve_counting() as paths:
            self.test_a_secret_split_by_every_mark_is_masked_and_the_same()
            self.test_every_stage_form_alone_is_masked_and_the_same()
            tally = PathTally()
            tally.take(paths)
        self.assertEqual(tally.refused(), {})
        self.assertGreater(tally.paths['sieve'], 100)

    def test_the_files_of_the_corpus_as_they_are_and_with_secrets(self):
        listed = os.environ.get(K1_CORPUS_VARIABLE)   # read before the environment is cleared
        if listed is None:
            directories = [PRODUCT_ROOT / 'docs']
        else:
            directories = [Path(part) for part in listed.split(os.pathsep) if part]
            self.assertTrue(directories, f'{K1_CORPUS_VARIABLE} is set and names no directory')
        absent = [str(directory) for directory in directories if not directory.is_dir()]
        self.assertEqual(absent, [], f'{K1_CORPUS_VARIABLE}: no such directory')
        rng = random.Random(K1_SEED)
        counts, skipped, started, injected = {}, {}, time.perf_counter(), 0
        sieve_rng = random.Random(f'{K1_SEED}/sieve')   # a stream of its own: the injection above stays what it was
        # K6a: the documents as they are, with the forms that hold `Digest` parameters (the full pass), with the forms that leave the sieve on
        plain, digest, sieved_documents = PathTally(), PathTally(), PathTally()
        with clean_environment(), linear.the_variant(), sieve_counting() as paths:
            secrets = common._environment_secrets()
            self.assertEqual(len(secrets), 9)   # seven values, the CRLF variant of the one with two lines, the plain form of the one with a hidden character
            for directory in directories:
                count, left_out = 0, Counter()
                for path, text in corpus_files(directory, left_out):
                    count += 1
                    # the document as it is: what of the composed values it shows by itself is not a leak of the injection
                    base = self.assert_same(secrets, text, str(path))   # secrets-guard: no values (fixtures of clean_environment, positions and lengths)
                    base_source = shown_form(self.assert_same_source(secrets, text, str(path)))   # secrets-guard: no values (fixtures of clean_environment, positions and lengths)
                    plain.take(paths)
                    lines = text.splitlines(keepends=True)
                    forms = stage_forms(rng, F0_TOKEN_NAMES[injected % len(F0_TOKEN_NAMES)])
                    injected += 1
                    for _stage, form, _hidden in forms:
                        at = rng.choice([0, len(lines), rng.randrange(len(lines) + 1)])
                        lines.insert(at, '\n' + form + '\n')
                    shown = self.assert_same(secrets, ''.join(lines), f'{path} with injected secrets')   # secrets-guard: no values (fixtures of clean_environment, positions and lengths)
                    digest.take(paths)
                    # not vacuous: what was put in is gone (counted against the same document without the injection, which may hold the value)
                    leaked = [stage for stage, _form, hidden in forms if shown.count(hidden) > base.count(hidden)]
                    self.assertEqual(leaked, [], f'{path}, seed {K1_SEED}: an injected secret is shown by the reference')
                    # one split secret alone in the document: a whole secret or another split would open the way for it (the cheap look)
                    gaps = split_forms(rng)
                    gap, form = gaps[injected % len(gaps)]
                    alone = self.assert_same_source(secrets, text + '\n\n' + form + '\n', f'{path} with one secret split by {gap!a}')   # secrets-guard: no values (fixtures of clean_environment, positions and lengths)
                    self.assertFalse(shown_form(alone).count(F0_ENV_PLAIN) > base_source.count(F0_ENV_PLAIN),
                                     f'{path}, seed {K1_SEED}: a split secret is shown')
                    for _gap, form in gaps:
                        lines.insert(rng.choice([0, len(lines), rng.randrange(len(lines) + 1)]), '\n\n' + form + '\n\n')
                    source = self.assert_same_source(secrets, ''.join(lines), f'{path} with injected and split secrets')   # secrets-guard: no values (fixtures of clean_environment, positions and lengths)
                    self.assertFalse(shown_form(source).count(F0_ENV_PLAIN) > base_source.count(F0_ENV_PLAIN),
                                     f'{path}, seed {K1_SEED}: a split secret is shown')
                    digest.take(paths)
                    # the same document with the forms that leave the sieve on, at the default threshold (a small one is filled up over it)
                    lines = text.splitlines(keepends=True)
                    forms = sieve_forms(sieve_rng, F0_TOKEN_NAMES[injected % len(F0_TOKEN_NAMES)])
                    for _stage, form, _hidden in forms:
                        lines.insert(sieve_rng.choice([0, len(lines), sieve_rng.randrange(len(lines) + 1)]), '\n' + form + '\n')
                    document = ''.join(lines)
                    if len(document) <= mask_sieve.THRESHOLD:
                        document += '\n' + PROSE
                    shown = self.assert_same(secrets, document, f'{path} with injected secrets, no Digest parameters')   # secrets-guard: no values (fixtures of clean_environment, positions and lengths)
                    leaked = [stage for stage, _form, hidden in forms if shown.count(hidden) > base.count(hidden)]
                    self.assertEqual(leaked, [], f'{path}, seed {K1_SEED}: an injected secret is shown by the reference')
                    sieved_documents.take(paths)
                counts[str(directory)], skipped[str(directory)] = count, dict(left_out)
        type(self).last_run = (counts, skipped)
        print(f'\nK1: seed {K1_SEED}, reference {frozen.SOURCE_SHA[:8]}, strings (files, each also with secrets) per directory {counts}, '
              f'skipped files {skipped}, {time.perf_counter() - started:.1f} s', file=sys.stderr)
        self.assertEqual([name for name, count in counts.items() if not count], [], f'a directory of the corpus gave no string; counts {counts}')
        print(f'K1 sieve: as they are {plain}, share {plain.share():.3f} of {plain.large()}; without Digest {sieved_documents}, '
              f'share {sieved_documents.share():.3f} of {sieved_documents.large()}; with Digest paths {dict(digest.paths)}', file=sys.stderr)
        for name, tally in (('as they are', plain), ('with Digest', digest), ('without Digest', sieved_documents)):
            self.assertEqual(tally.refused(), {}, f'{name}, seed {K1_SEED}')
        documents = sum(counts.values())
        if listed is None:   # the corpus of the repository is never too small for the floors
            self.assertGreaterEqual(min(documents, plain.large()), SIEVE_FLOOR)
            self.assertGreater(digest.paths['full:digest'], 0)
        for name, tally in (('as they are', plain), ('without Digest', sieved_documents)):
            if tally.large() >= SIEVE_FLOOR:
                self.assertGreaterEqual(tally.share(), SIEVE_SHARE,
                                        f'seed {K1_SEED}: too few large strings {name} finish with the sieve: {dict(tally.paths)}')
        if documents >= SIEVE_FLOOR:
            self.assertEqual(sieved_documents.missing_stages(), {}, f'seed {K1_SEED}: stages below the floor, {sieved_documents}')


class FrozenCorpusToolTest(unittest.TestCase):
    """K1 itself, run on corpora made here (`SKILLSYNC_K1_CORPUS`)."""

    NAME = 'test_the_files_of_the_corpus_as_they_are_and_with_secrets'

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)

    def run_k1(self, listed):
        result = unittest.TestResult()
        with mock.patch.dict(os.environ, {K1_CORPUS_VARIABLE: listed}, clear=True):
            FrozenCorpusTest(self.NAME).run(result)
        self.assertEqual(result.testsRun, 1)
        self.assertEqual(result.errors, [])
        return [message for _test, message in result.failures]

    def test_a_document_that_holds_the_test_values_is_no_leak(self):
        held = [F0_VALUE, F0_VALUE[::-1], 'second-' + F0_VALUE, F0_ENV_PLAIN, F0_TOKENS['AK' + 'IA']]
        (self.root / 'holds.md').write_text('# a log of an earlier run\n\n' + '\n\n'.join('saw ' + value + ' here' for value in held) + '\n',
                                            encoding='utf-8')
        with clean_environment():   # the case is not vacuous: the document shows the value by itself
            self.assertIn(F0_VALUE, frozen.redact((self.root / 'holds.md').read_text(encoding='utf-8'), common._environment_secrets()))
        self.assertEqual(self.run_k1(str(self.root)), [])

    def test_utf16_is_read_and_binary_and_empty_files_are_counted(self):
        (self.root / 'wide.txt').write_bytes(('to' + 'ken=' + F0_VALUE + '\n').encode('utf-16'))
        (self.root / 'blob.bin').write_bytes(b'a\x00b')
        (self.root / 'none.txt').write_bytes(b'')
        self.assertEqual(self.run_k1(str(self.root)), [])
        counts, skipped = FrozenCorpusTest.last_run
        self.assertEqual((counts[str(self.root)], skipped[str(self.root)]), (1, {'binary': 1, 'empty': 1}))

    def test_a_masking_that_shows_everything_is_red(self):
        """The control of the two "is shown" assertions of K1: product and frozen copy agree (both give the input back), so only they can fail.
        The message names the file, never its text."""
        marker = 'a line of the document that no message may repeat'
        (self.root / 'plain.md').write_text(marker + '\n', encoding='utf-8')
        plain = mock.patch.multiple(common, redact=lambda value: value)
        source = mock.patch.multiple(common, redact_markdown_source=lambda value: value)
        frozen_plain = mock.patch.multiple(frozen, redact=lambda value, secrets: value)
        frozen_source = mock.patch.multiple(frozen, redact_markdown_source=lambda value, secrets: value)
        for name, patches, expected in (
                ('injected', (plain, source, frozen_plain, frozen_source), 'an injected secret is shown'),
                ('split', (source, frozen_source), 'a split secret is shown')):   # `redact` stays: the injected ones are masked
            with self.subTest(case=name):
                for patch in patches:
                    patch.start()
                try:
                    failures = self.run_k1(str(self.root))
                finally:
                    for patch in reversed(patches):
                        patch.stop()
                self.assertEqual(len(failures), 1)
                self.assertIn(expected, failures[0])
                self.assertFalse(marker in failures[0], f'{name}: the message of the failure repeats the document')

    def test_the_floors_of_the_sieve_hold_for_a_corpus_of_small_files(self):
        for number in range(SIEVE_FLOOR):
            (self.root / f'note{number}.md').write_text(f'# note {number}\n\nplain\n', encoding='utf-8')
        self.assertEqual(self.run_k1(str(self.root)), [])

    def test_a_corpus_that_turns_the_sieve_off_fails(self):
        """The control of the share of K6a: every document holds a dotted capital I, so every large string takes the full pass."""
        for number in range(SIEVE_FLOOR):
            (self.root / f'note{number}.md').write_text(f'# note {number} \u0130\n\n' + PROSE, encoding='utf-8')
        failures = self.run_k1(str(self.root))
        self.assertEqual(len(failures), 1)
        self.assertIn('finish with the sieve', failures[0])

    def test_a_missing_and_an_empty_directory_fail(self):
        empty = self.root / 'empty'
        empty.mkdir()
        absent = str(self.root / 'absent')
        good = self.root / 'good'
        good.mkdir()
        (good / 'plain.md').write_text('plain\n', encoding='utf-8')
        documents = str(good)
        for name, listed, expected in (('absent', absent, 'no such directory'), ('empty', str(empty), 'gave no string'),
                                       ('good and empty', documents + os.pathsep + str(empty), 'gave no string'),
                                       ('no directory named', os.pathsep, 'names no directory')):
            with self.subTest(case=name):
                failures = self.run_k1(listed)
                self.assertEqual(len(failures), 1)
                self.assertIn(expected, failures[0])


# --------------------------------------------------------------------------- the hand written cases and the counterexamples of the gates


class FrozenHandWrittenTest(unittest.TestCase):
    """`basic_cases()` and `structured_cases()` (the first part holds them against `perfpy_reference`) against the self-contained copy."""

    def test_basic_and_structured_cases(self):
        absent = os.path.join(tempfile.gettempdir(), 'skillsync-f0-absent-config', 'config.yaml')
        changed, cases = 0, basic_cases()
        with environment(), mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': absent}), linear.the_variant():
            secrets = common._environment_secrets()
            for value in cases + structured_cases():
                expected = frozen.redact(value, secrets)
                self.assertEqual(common.redact(value), expected, ascii(value))
                changed += expected != value
            for text in cases:
                self.assertEqual(common.redact_markdown_source(text), frozen.redact_markdown_source(text, secrets), ascii(text))
            with sieve_threshold(-1), sieve_counting() as paths:   # K2 with the sieve
                for value in cases + structured_cases():
                    self.assertEqual(common.redact(value), frozen.redact(value, secrets), ascii(value))
                for text in cases:
                    self.assertEqual(common.redact_markdown_source(text), frozen.redact_markdown_source(text, secrets), ascii(text))
                tally = PathTally()
                tally.take(paths)
        self.assertEqual(tally.refused(), {})
        self.assertGreater(tally.paths['sieve'], len(cases) // 2)
        self.assertGreater(changed, len(cases) // 2)

    def test_the_special_letters_are_masked(self):
        with clean_environment():
            for head in SPECIAL_KEYS + SPECIAL_AUTH:
                for text in (f'{head}={F0_VALUE}', f'{head}\n: {F0_VALUE}'):
                    with self.subTest(text=ascii(text)):
                        shown = common.redact(text)
                        self.assertEqual(shown, frozen.redact(text, []))
                        self.assertNotIn(F0_VALUE, shown)


PROSE = ('plain prose of a long document, nothing to hide here\n' * 100)   # longer than the threshold of the sieve (4096)


class FrozenGateRegressionsTest(unittest.TestCase):
    """The counterexamples of the `pre-implement` gates (spec, K2), each in a text longer than the threshold of the sieve: the same text
    as the frozen copy, and the hidden part is not shown; then the same with the filler cut to two lines and the threshold at -1."""

    def check(self, cases):
        """`cases`: `(name, text, hidden parts)`."""
        with clean_environment(), linear.the_variant():
            secrets = common._environment_secrets()
            for name, text, hidden in cases:
                with self.subTest(case=name):
                    self.assertGreater(len(text), 4096)
                    expected = frozen.redact(text, secrets)
                    with sieve_counting() as paths:
                        self.assertTrue(common.redact(text) == expected, f'differs from the frozen copy: {name}')
                        tally = PathTally()
                        tally.take(paths)
                    self.assertEqual(tally.refused(), {}, name)
                    self.assertEqual([part for part in hidden if part in expected], [])
                    short = text.replace(PROSE, 'a note\n\n')
                    with sieve_threshold(-1), sieve_counting() as paths:
                        expected = frozen.redact(short, secrets)
                        self.assertTrue(common.redact(short) == expected, f'differs from the frozen copy with the sieve: {name}')
                        self.assertEqual([part for part in hidden if part in expected], [])
                        tally = PathTally()
                        tally.take(paths)
                    self.assertEqual(tally.refused(), {}, name)
                    self.assertGreater(tally.large(), 0, name)

    def test_authorization_with_the_scheme_a_blank_line_before_the_value(self):
        """Round 1, the safety net: the scheme (`Basic`, `Digest`) must not be taken for the value."""
        head = F0_AUTH + ':'
        self.check([(f'{scheme} {end!a}', PROSE + head + end + scheme + end + end + F0_VALUE + end + PROSE, [F0_VALUE])
                    for scheme in ('Basic', 'Digest') for end in ('\n', '\r\n')])

    def test_every_csi_mark_without_its_bracket(self):
        """Rounds 2 and 3 (C-A, C-B): the second pass over the shapes depends on a mark anywhere in the text, also one that only the mask
        makes; the marks are read from the product, and each must end with `[` (that is how a mask makes one)."""
        marks = secret_words._CSI_MARKS
        self.assertEqual(len(marks), 7)   # the seven starts of the spec
        self.assertEqual(sorted(marks), sorted(start + '[' for start in CSI_STARTS))
        self.assertEqual([mark for mark in marks if not mark.endswith('[')], [])
        token, key_id = F0_TOKENS['gh' + 'p_'], F0_TOKENS['AK' + 'IA']
        far = '\n' + PROSE + 'id ' + key_id + token + '\n'
        cases = []
        for mark in marks:
            bare = mark[:-1]
            for what, glued in (('token', token), ('access key', key_id), ('environment secret', F0_ENV_PLAIN),
                                ('private key', F0_BEGIN + '\n' + F0_VALUE + '\n' + F0_END)):
                hidden = [token, F0_VALUE if what == 'private key' else glued]
                cases.append((f'{bare!a} before {what}', 'log ' + bare + glued + far, hidden))
            cases.append((f'{mark!a} far from the glued tokens', 'printf ' + mark + '31m\n' + far, [token, key_id]))
        self.check(cases)

    def test_a_token_that_takes_the_end_line_of_a_private_key(self):
        """Rounds 5 and 6: the shape eats `-----END`, so the block goes on over everything behind it."""
        cases = []
        for name in ('gh' + 'p_', 'gl' + 'pat-', 'ey' + 'J'):
            tail = 'x = a[0]\n' + 'later line ' + F0_VALUE + '\nlast]\n' + PROSE
            text = PROSE + F0_BEGIN + '\nabc\n' + F0_TOKENS[name] + F0_END + '\n' + tail
            cases.append((name, text, [F0_TOKENS[name], F0_VALUE]))
        self.check(cases)

    def test_a_private_key_with_a_cut_end_line(self):
        """Round 1, W1: the block ends at the next `-----`, not at the END line."""
        body = F0_VALUE[::-1]
        self.check([('cut END', PROSE + F0_BEGIN + '\nabc\n' + F0_END[:-5] + '\n' + body + '\n-----\n' + PROSE, [body])])

    def test_every_key_with_the_separator_in_the_next_line(self):
        """Round 5."""
        cases = []
        for end in ('\n', '\r\n', '\x0c'):
            for quote in ('', '"', "'"):
                block = ''.join(f'{quote}{key}{quote}{end}= {F0_VALUE}{end}{PROSE[:60]}' for key in F0_KEYS)
                cases.append((f'{quote!a} {end!a}', PROSE + block, [F0_VALUE]))
        cases.append(('a comment', PROSE + '# monkey patch ' + 'api' + '_key\n= "' + F0_VALUE + '"\n' + PROSE, [F0_VALUE]))
        self.check(cases)

    def test_a_quoted_value_over_the_line_breaks_of_splitlines(self):
        r"""Rounds 2 and 6: `\x0b` and the like end a line for `splitlines`, not a quoted value; also at the very start of the text."""
        cases = []
        for inner in ('\x0b', '\x0c', '\x1c', '\u2028'):
            for head in ('pat=', 'DB_PWD: ', 'to' + 'ken: '):
                value = head + '"a' + inner + 'b' + inner + F0_VALUE + '"\n'
                cases.append((f'{head}{inner!a} at the start', value + PROSE, [F0_VALUE]))
                cases.append((f'{head}{inner!a} inside', PROSE + value + PROSE, [F0_VALUE]))
        self.check(cases)

    def test_the_trigger_and_the_secret_in_the_first_and_the_last_line_of_the_text(self):
        """Rounds 1 and 2 (W-B): a window cut by the start or the end of the text."""
        token = F0_TOKENS['gh' + 'p_']
        forms = (
            ('url', f0_url(random.Random(0)), F0_VALUE),
            ('token', token, token),
            ('authorization', F0_AUTH + ':\nBasic\n\n' + F0_VALUE, F0_VALUE),
            ('bearer', F0_BEARER + '\n\n' + F0_VALUE, F0_VALUE),
            ('key value', 'pass' + 'word\n=\n' + F0_VALUE, F0_VALUE),
            ('short pair', 'pat="' + F0_VALUE + '"', F0_VALUE),
            ('private key', F0_BEGIN + '\n' + F0_VALUE + '\n' + F0_END, F0_VALUE),
            ('digest', F0_AUTH + ': Digest username="x", response="' + F0_VALUE + '"', F0_VALUE),
        )
        cases = []
        for name, form, hidden in forms:
            cases += [(name + ' first', form + '\n' + PROSE, [hidden]), (name + ' last', PROSE + form, [hidden]),
                      (name + ' last with an end', PROSE + form + '\r\n', [hidden])]
        self.check(cases)

    def test_every_line_break_of_splitlines(self):
        token = F0_TOKENS['gh' + 'p_']
        cases = []
        for end in ('\n', '\r\n', '\r', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\x85', '\u2028', '\u2029'):
            filler = ('plain prose' + end) * 500
            forms = [
                ('key value', 'pass' + 'word' + end + '=' + end + F0_VALUE, F0_VALUE),
                ('quoted key', '"to' + 'ken"' + end + ':' + end + '"' + F0_VALUE + '"', F0_VALUE),
                ('authorization', F0_AUTH + ':' + end + 'Basic' + end + end + F0_VALUE, F0_VALUE),
                ('bearer', F0_BEARER + end + F0_VALUE, F0_VALUE),
                ('token', token, token),
                ('url', f0_url(random.Random(0)), F0_VALUE),
                ('short pair', 'DB_PWD=' + F0_VALUE, F0_VALUE),
                ('private key', F0_BEGIN + end + F0_VALUE + end + F0_END, F0_VALUE),
            ]
            if end[0] not in '\r\n':   # a quoted value goes over this break
                forms.append(('quoted value', 'pwd="a' + end + F0_VALUE + '"', F0_VALUE))
            cases += [(f'{name} {end!a}', filler + form + end + filler, [hidden]) for name, form, hidden in forms]
        self.check(cases)

    def test_empty_lines_between_the_trigger_and_the_value(self):
        """The `\\s*` of the patterns over any number of empty lines and lines of blanks."""
        cases = []
        for blank in ('\n', '\r\n', ' \t\n'):
            for count in (1, 2, 3, 40):
                gap = blank * count
                for name, form in (
                        ('key', 'pass' + 'word' + gap + '=' + gap + F0_VALUE),
                        ('key with a quote', '"api' + '_key"' + gap + ':' + gap + '"' + F0_VALUE + '"'),
                        ('authorization', F0_AUTH + gap + ':' + gap + F0_VALUE),
                        ('scheme', F0_AUTH + ':' + gap + 'Basic' + gap + F0_VALUE),
                        ('bearer', F0_BEARER + gap + F0_VALUE)):
                    cases.append((f'{name} {blank!a} x{count}', PROSE + form + '\n' + PROSE, [F0_VALUE]))
        self.check(cases)

    def test_quotes_of_serialized_json_after_the_authorization_key(self):
        cases = []
        for quote in HEADER_QUOTES:
            key = '{' + quote + F0_AUTH + quote
            for name, form in (
                    ('plain', key + ': ' + quote + F0_VALUE + quote + '}'),
                    ('basic', key + ': ' + quote + 'Basic ' + F0_VALUE + quote + '}'),
                    ('next line', key + '\n:\n' + quote + F0_BEARER + ' ' + F0_VALUE + quote + '}'),
                    ('digest', key + ': ' + quote + 'Digest username=' + quote + 'x' + quote + ', response=' + quote + F0_VALUE + quote)):
                cases.append((f'{name} {quote!a}', PROSE + form + '\n' + PROSE, [F0_VALUE]))
        self.check(cases)

    def test_a_glued_token_at_the_start_of_a_line_and_behind_a_literal_escape(self):
        cases = []
        for token in F0_LONG_TOKENS:
            for before in ('x', 'x3', '\\033', '\\e', '\\033[0m'):
                name = f'{before!a} {token[:6]}'
                cases.append((name + ' line start', PROSE + before + token + ' y\n' + PROSE, [token]))
                cases.append((name + ' text start', before + token + '\n' + PROSE, [token]))
                cases.append((name + ' inside', PROSE + 'log ' + before + token + '\n' + PROSE, [token]))
        self.check(cases)

    def test_digest_over_several_lines(self):
        head, value = F0_AUTH, F0_VALUE
        response = 'response="' + value + '"'
        forms = (
            ('parameters in lines', head + ': Digest username="x",\n realm="r",\n ' + response),
            ('scheme on its own line', head + ':\nDigest\nusername="x",\n' + response),
            ('separator on its own line', head + '\n:\nDigest username="x", ' + response),
            ('the key and digest in separate lines', head.lower() + ':\ndigest\n\nusername="x"\n,\n' + response),
            ('the value behind `=` in the next line', head + ': Digest username="x", response=\n"' + value + '"'),
        )
        self.check([(name, PROSE + form + '\n' + PROSE, [value]) for name, form in forms])
        # without a delimiter it is no header: only the same text as the frozen copy
        self.check([('no delimiter', PROSE + head.lower() + '\ndigest username="x", ' + response + '\n' + PROSE, [])])


# --------------------------------------------------------------------------- K2: random cases

_WORDS = (F0_KEYS + [key.upper() for key in F0_KEYS[:5]] + F0_SHORT + [F0_AUTH, F0_AUTH.upper(), F0_AUTH.lower(), F0_BEARER,
          F0_BEARER.lower(), 'Basic', 'basic', 'Digest', 'digest', 'author', 'passw', 'monkey', 'path'] + SPECIAL_KEYS + SPECIAL_AUTH)
_GLUE = (['=', ':', '"', "'", '\\', ' ', ' ', ' ', '\t', ',', ';', '@', '/', '//', '://', 'http', 'https', '.', '-', '_', '#', 'x', 'user',
          '[', ']', '{', '}', '(', ')', MASK, '-----', '-----BEGIN ', '-----END ', 'PRIVATE KEY', 'CERTIFICATE',
          'zażółć', 'gęślą', 'ß', 'é', 'Ω', '😀', '\u0130', '\u0131', '\u017f', '\u212a'] + BREAKS)
_SECRETS = [F0_VALUE, F0_VALUE, F0_ENV_PLAIN, F0_ENV_LONGER, F0_ENV_OVERLAP, F0_ENV_PLAIN + F0_ENV_OVERLAP[8:], F0_ENV_LINES,
            F0_ENV_LINES.replace('\n', '\r\n'), F0_ENV_HIDDEN, F0_ENV_HIDDEN_PLAIN, F0_ENV_PLAIN[:9], 'REDACTED', 'EDACTED]', F0_ENV_MARKS, F0_ENV_SHORT_FORM]


def scattered(rng, text):
    """`text` with one or two hidden characters inside (`gh<ZWSP>p_`, `pass<CGJ>word`)."""
    for _ in range(rng.choice([1, 1, 2])):
        at = rng.randrange(1, max(len(text), 2))
        text = text[:at] + rng.choice(HIDDEN) + text[at:]
    return text


def piece(rng):
    roll = rng.random()
    if roll < 0.22:
        text = rng.choice(_WORDS)
    elif roll < 0.32:
        text = rng.choice(_SECRETS)
    elif roll < 0.38:
        text = F0_TOKENS[rng.choice(F0_TOKEN_NAMES)]
    elif roll < 0.41:
        text = rng.choice(CSI_STARTS) + rng.choice(['', '[', '[01;31m', '[K', '[38;5;208m'])
    elif roll < 0.43:
        text = rng.choice([F0_BEGIN, F0_END, F0_BEGIN[:-3], F0_END[:-5], F0_BEGIN.replace('RSA ', ''), f0_url(rng)])
    else:
        return rng.choice(_GLUE)
    return scattered(rng, text) if rng.random() < 0.12 else text


def mixed_case(rng):
    """Pieces in any order: nested, overlapping and glued secrets, triggers without a delimiter."""
    text = ''.join(piece(rng) for _ in range(rng.randrange(1, 16)))
    return text.replace('\n', '\r\n') if rng.random() < 0.1 else text


def edge(rng):
    """What stands where a window of lines could end: any of the line breaks, more of them, spaces, hidden characters, carriage returns."""
    breaks = ''.join(rng.choice(BREAKS) for _ in range(rng.choice([0, 1, 1, 1, 2, 3])))
    return rng.choice(['', '', ' ', '\t']) + breaks + rng.choice(['', '', ' ', '  ', rng.choice(HIDDEN)])


def filler_line(rng):
    return rng.choice(['', '  ', 'plain line', 'zażółć gęślą jaźń', 'a = 1', 'see the path: /x/y', '# a note', ']', '- item', 'x' * 30])


def lines_around(rng, text):
    before = [filler_line(rng) for _ in range(rng.randrange(0, 4))]
    after = [filler_line(rng) for _ in range(rng.randrange(0, 4))]
    return rng.choice(['\n', '\r\n']).join(before + [text] + after)


def key_value_case(rng):
    """A window edge inside the `\\s*` between a key and its delimiter or value."""
    quote = f0_quote(rng)
    key = rng.choice(SPECIAL_KEYS if rng.random() < 0.2 else F0_KEYS)
    head = rng.choice(['', '"', '# monkey patch ', 'my_', 'key ']) + key + rng.choice([quote, '"', ''])
    value = rng.choice([quote + F0_VALUE + quote, quote + F0_VALUE + rng.choice(BREAKS) + F0_VALUE + quote, '"' + F0_VALUE,
                        F0_TOKENS[rng.choice(F0_TOKEN_NAMES)], F0_ENV_LINES])
    text = head + edge(rng) + rng.choice(['=', ':']) + edge(rng) + value
    return lines_around(rng, scattered(rng, text) if rng.random() < 0.15 else text)


def header_case(rng):
    """`Authorization` and `Bearer` across line ends."""
    scheme = rng.choice(['', 'Basic', 'basic', 'Digest', 'digest', F0_BEARER, 'BEARER'])
    if rng.random() < 0.6:
        text = rng.choice(SPECIAL_AUTH if rng.random() < 0.25 else [F0_AUTH, F0_AUTH.lower()]) + edge(rng) + rng.choice([':', '=']) + edge(rng) + scheme + edge(rng)
    else:
        text = rng.choice([F0_BEARER, F0_BEARER.lower(), 'x ' + F0_BEARER]) + edge(rng) + rng.choice(['', ' '])
    text += rng.choice([F0_VALUE, F0_VALUE, F0_ENV_PLAIN, F0_TOKENS[rng.choice(F0_TOKEN_NAMES)], '"' + F0_VALUE + '"'])
    return lines_around(rng, scattered(rng, text) if rng.random() < 0.15 else text)


def quoted_header_case(rng):
    """`Authorization` with quotes around the key, the value or both, and the parameters of `Digest` (MASK-GAPS), also cut off and across lines."""
    key_quote, quote = rng.choice(['', *HEADER_QUOTES]), rng.choice(['', *HEADER_QUOTES, *HEADER_QUOTES])
    scheme = rng.choice(['', 'Basic', 'basic', 'Digest', 'digest', 'DIGEST', F0_BEARER])
    secret = rng.choice([F0_VALUE, F0_VALUE, F0_ENV_PLAIN, F0_TOKENS[rng.choice(F0_TOKEN_NAMES)]])
    value = digest_parameters(rng, secret) if scheme.lower() == 'digest' and rng.random() < 0.8 else secret
    gap = edge(rng) if rng.random() < 0.3 else ' '
    text = (key_quote + rng.choice([F0_AUTH, F0_AUTH.lower(), rng.choice(SPECIAL_AUTH)]) + key_quote + rng.choice([':', ': ', '=', ' = ', ':' + edge(rng)])
            + quote + (scheme + gap if scheme else '') + value + rng.choice([quote, quote, '']) + rng.choice(['', ', other', '}', '; x=1', ' ' + F0_VALUE[::-1]]))
    return lines_around(rng, scattered(rng, text) if rng.random() < 0.15 else text)


def glued_token_case(rng):
    """A token with no boundary before it: glued to a letter, a digit, a literal escape or another token (MASK-GAPS), with a long and a short body."""
    tokens = F0_LONG_TOKENS + [F0_TOKENS[name] for name in F0_TOKEN_NAMES]
    text = ''.join(rng.choice(GLUED_TO) + rng.choice(F0_LONG_TOKENS if rng.random() < 0.7 else tokens) + rng.choice(['', ' ', '-', '_', '!', '\n'])
                   for _ in range(rng.choice([1, 1, 2, 3])))
    if rng.random() < 0.2:
        text = rng.choice(['gh' + 'p_', 'gl' + 'pat-', 'github' + '_pat_']) + text
    return lines_around(rng, scattered(rng, text) if rng.random() < 0.15 else text)


def special_letter_case(rng):
    """A key or a header spelled with a character outside ASCII that IGNORECASE reads as an ASCII letter (dotted and dotless i, long s,
    Kelvin). The value is `F0_VALUE`, which no other stage takes: only the key or the header can mask it."""
    head = rng.choice(SPECIAL_KEYS + SPECIAL_AUTH)
    quote = f0_quote(rng)
    gap = lambda: rng.choice(['', '', ' ', '\t', '\n', '\r\n', '\x0c', '\n\n', '\u2028'])   # noqa: E731
    return lines_around(rng, head + gap() + rng.choice(['=', ':']) + gap() + quote + F0_VALUE + quote)


def private_key_case(rng):
    """Blocks of a private key over the whole text: cut off, two in a row, a token shape that takes the END line with it."""
    parts = []
    for _ in range(rng.choice([1, 1, 2])):
        parts.append(rng.choice([F0_BEGIN, F0_BEGIN, F0_BEGIN[:-5], rng.choice(_WORDS) + '=' + F0_BEGIN]))
        parts += [rng.choice([F0_VALUE, F0_VALUE[::-1], '', 'token: ' + F0_VALUE]) for _ in range(rng.randrange(0, 4))]
        closing = rng.choice([F0_END, F0_END, F0_END[:-5], '',
                              F0_TOKENS[rng.choice(F0_TOKEN_NAMES)] + F0_END,
                              F0_TOKENS['ey' + 'J'] + F0_END, F0_TOKENS['gl' + 'pat-'] + F0_END])
        parts.append(closing)
        parts += [rng.choice([F0_VALUE, 'after]', filler_line(rng), 'pass' + 'word=' + F0_VALUE]) for _ in range(rng.randrange(0, 5))]
    return lines_around(rng, rng.choice(['\n', '\r\n', '\r']).join(parts))


def short_pair_case(rng):
    """`pat` / `pwd` with a quoted value over the line breaks that `VALUE_PATTERN` takes and `splitlines` cuts at."""
    quote = rng.choice(['"', "'"])
    inner = rng.choice(['\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\x85', '\u2028', '\u2029', '\\"', ' ', '\n'])
    head = rng.choice(['pat=', 'PAT=', '"pwd": ', 'DB_PWD: ', 'githubPat:', 'GITHUB_PAT_RO:', 'azure-pat = ', 'pwd=', rng.choice(F0_KEYS) + '='])
    return lines_around(rng, head + quote + F0_VALUE + inner + F0_VALUE[::-1] + rng.choice([quote, '', '\\']))


def csi_case(rng):
    """Every start of a CSI sequence, with and without `[`, glued to tokens, secrets and a header."""
    start = rng.choice(CSI_STARTS) + rng.choice(['', '', '[', '[01;31m', '[m', '[K'])
    glued = rng.choice([F0_TOKENS[rng.choice(F0_TOKEN_NAMES)], F0_VALUE, F0_ENV_PLAIN, F0_BEGIN, 'AK' + 'IA' + _UPPER])
    other = F0_TOKENS[rng.choice(F0_TOKEN_NAMES)]
    parts = [start + glued, filler_line(rng), rng.choice(['AK' + 'IA', '']) + rng.choice(['\\x1b[0m', '\\e[1m', '\x1b[0m', '']) + other]
    rng.shuffle(parts)
    return lines_around(rng, rng.choice(['\n', ' ', '']).join(parts))


def long_case(rng):
    """A text longer than the threshold of the sieve (4096): filler, a few secrets far apart and now and then a part that turns the sieve off."""
    lines = [filler_line(rng) for _ in range(rng.randrange(250, 500))]
    makers = (key_value_case, header_case, quoted_header_case, glued_token_case, private_key_case, short_pair_case, mixed_case)
    for _ in range(rng.randrange(1, 7)):
        lines.insert(rng.randrange(len(lines) + 1), rng.choice(makers)(rng))
    for _ in range(2):
        stage_text = rng.choice(stage_forms(rng, rng.choice(F0_TOKEN_NAMES)))[1]
        lines.insert(rng.choice([0, len(lines), rng.randrange(len(lines) + 1)]), stage_text)
    if rng.random() < 0.1:
        lines.insert(rng.randrange(len(lines)), rng.choice(['\u0130', '\u0131', '\u017f', '\u212a', '\x1b', '\\e']))
    length = sum(len(line) + 1 for line in lines) - 1
    while length <= 4096:
        lines.insert(rng.randrange(len(lines) + 1), filler_line(rng))
        length = sum(len(line) + 1 for line in lines) - 1
    return rng.choice(['\n', '\n', '\r\n']).join(lines)


def html_case(rng):
    """The fields that hold HTML: secrets split between inline parts and blocks."""
    secret = rng.choice([F0_ENV_PLAIN, F0_ENV_LONGER, F0_ENV_HIDDEN, F0_ENV_HIDDEN_PLAIN, F0_VALUE, F0_TOKENS[rng.choice(F0_TOKEN_NAMES)]])
    at = rng.randrange(1, len(secret))
    split = secret[:at] + rng.choice(['<b>', '</em>', '<code>', '</p><p>', '<br>', '<a href="x">']) + secret[at:]
    key = rng.choice(F0_KEYS)
    body = rng.choice([split, secret, key[:3] + '<strong>' + key[3:] + '</strong>=' + F0_VALUE, key + '<br>=' + secret,
                       f'<a href="{f0_url(rng)}">{F0_AUTH}: {F0_BEARER} {F0_VALUE}</a>'])
    rendered = rng.choice(['<p id="a">{}</p>', '<h2 id="b">{}</h2>', '<ul><li>{}</li><li>{}</li></ul>', '{}']).format(body, filler_line(rng))
    return {rng.choice(['html', 'moreHtml', 'titleHtml']): rendered, 'note': secret}


def markdown_piece(rng):
    """A secret split by one or several gaps (also nested in a longer one, or behind a key), or any other piece."""
    roll = rng.random()
    if roll < 0.55:
        secret = rng.choice([F0_ENV_PLAIN, F0_ENV_PLAIN, F0_ENV_LONGER, F0_ENV_OVERLAP, F0_ENV_PLAIN + F0_ENV_OVERLAP[8:], F0_ENV_LINES,
                             F0_ENV_HIDDEN, F0_ENV_HIDDEN_PLAIN, F0_ENV_MARKS, F0_ENV_SHORT_FORM, F0_ENV_PLAIN[:12], F0_TOKENS[rng.choice(F0_TOKEN_NAMES)]])
        for _ in range(rng.choice([0, 1, 1, 1, 2, 3])):
            secret = split_at(rng, secret, rng.choice(GAPS))
        return rng.choice(['', '', rng.choice(F0_KEYS) + '=', F0_BEARER + ' ', '**' + rng.choice(F0_KEYS) + '**: ', '## ', '> ', '`']) + secret
    if roll < 0.65:
        return rng.choice(GAPS)
    return piece(rng)


def markdown_case(rng):
    text = ''.join(markdown_piece(rng) for _ in range(rng.randrange(1, 7)))
    return lines_around(rng, text) if rng.random() < 0.4 else text


def stage_text(rng, stage):
    """A secret that the windowed stage `stage` masks."""
    quote = f0_quote(rng)
    if stage.startswith('shape:'):
        literals = next(names for names, _pattern in frozen.TOKEN_SHAPES if names[0] == stage[len('shape:'):])
        return 'x ' + F0_TOKENS[rng.choice(literals)] + ' y'
    if stage == 'url':
        return 'at ' + f0_url(rng)
    if stage == 'authorization':
        return F0_AUTH + rng.choice([': ', '=', ':\n']) + rng.choice(['', 'Basic ', F0_BEARER + ' ']) + F0_VALUE
    if stage == 'bearer':
        return F0_BEARER + rng.choice([' ', '\n']) + F0_VALUE
    if stage == 'key-value':
        return rng.choice(F0_KEYS) + rng.choice(['=', ': ', '\n= ', ':\n']) + quote + F0_VALUE + quote
    return rng.choice(['pat=', 'DB_PWD=', 'githubPat: ']) + quote + F0_VALUE + quote


def stage_window_case(rng):
    """One secret of one windowed stage among lines of filler, so that the windows are shorter than the text (K6a)."""
    before = [filler_line(rng) for _ in range(rng.randrange(3, 12))]
    after = [filler_line(rng) for _ in range(rng.randrange(3, 12))]
    return rng.choice(['\n', '\r\n']).join(before + [stage_text(rng, rng.choice(WINDOWED_STAGES))] + after)


K2_MARKDOWN_CASES = 6000


# (name, generator, number of cases, the least number of cases in which the reference changed something)
F0_GENERATORS = (
    ('mixed', mixed_case, 14000, 7000),
    ('key value across lines', key_value_case, 4000, 3000),
    ('header across lines', header_case, 3000, 2200),
    ('quoted header', quoted_header_case, 3000, 2700),
    ('glued token', glued_token_case, 2000, 1800),
    ('private key', private_key_case, 2000, 1500),
    ('short pair', short_pair_case, 1500, 1100),
    ('csi', csi_case, 1500, 1100),
    ('html', html_case, 1500, 1100),
    ('long', long_case, 400, 390),
    ('special letters', special_letter_case, 2000, 1900),
    ('stage windows', stage_window_case, 1700, 1700),
)
SPECIAL_LETTERS = ('\u0130', '\u0131', '\u017f', '\u212a')


def without_note(value):
    """What of a case counts as changed: of an HTML case only the field that holds HTML (the `note` next to it is masked anyway)."""
    return {key: part for key, part in value.items() if key != 'note'} if isinstance(value, dict) else value


class FrozenRandomTest(unittest.TestCase):
    """K2: random cases against the frozen copy, at the default threshold of the sieve and with every text in the sieve, with the counters of the
    paths (K6a)."""

    def fail_with_example(self, value, product, reference, where):
        """Fails with a shorter example of the difference; the difference found first is in the message whatever the shrinking does."""
        first = f'{where}; found on {ascii(value)[:2000]}'
        try:
            small = shrink(value, lambda text: product(text) != reference(text)) if isinstance(value, str) else value
            example = f'smallest example {ascii(small)}: product {ascii(product(small))}, reference {ascii(reference(small))}'
        except Exception as error:   # the shrinking may give a value that one side does not take
            example = f'the shrinking stopped: {error!r}'
        self.fail(f'differs from the frozen copy: {first}; {example}')

    def run_cases(self, values, share):
        changed, total, started = Counter(), Counter(), time.perf_counter()
        longer, letters = 0, Counter()
        # K6a: the long group at the default threshold; every other group at the default threshold (short) and then at -1
        short, long, lowered = PathTally(), PathTally(), PathTally()
        for name, make, count, _least in F0_GENERATORS:
            rng = random.Random(f'{K2_SEED}/{share}/{name}')   # each group has its own stream: a failure repeats without the others
            with clean_environment(values), linear.the_variant(), sieve_counting() as paths:
                secrets = common._environment_secrets()
                for index in range(max(count // share, 1)):
                    value = make(rng)
                    expected = frozen.redact(value, secrets)
                    if common.redact(value) != expected:
                        self.fail_with_example(value, common.redact, lambda text: frozen.redact(text, secrets),
                                               f'redact, seed {K2_SEED}, group {name!r}, case {index}, share {share}')
                    (long if name == 'long' else short).take(paths)
                    if name != 'long':
                        with sieve_threshold(-1):
                            if common.redact(value) != expected:
                                self.fail_with_example(value, common.redact, lambda text: frozen.redact(text, secrets),
                                                       f'redact with the sieve, seed {K2_SEED}, group {name!r}, case {index}, share {share}')
                            lowered.take(paths)
                    total[name] += 1
                    changed[name] += without_note(expected) != without_note(value)
                    if name == 'long':
                        longer += len(value) > 4096
                    if name == 'special letters' and F0_VALUE not in expected:
                        letters.update(letter for letter in SPECIAL_LETTERS if letter in value)
        print(f'\nK2: seed {K2_SEED}, share {share}, {sum(total.values())} cases, {time.perf_counter() - started:.1f} s, '
              f'long over 4096: {longer}/{total["long"]}, masked with a special letter: {dict((ascii(k), v) for k, v in letters.items())}, '
              f'changed/total {({name: f"{changed[name]}/{total[name]}" for name in total})}', file=sys.stderr)
        self.assertEqual(longer, total['long'], f'seed {K2_SEED}: a long case is not longer than 4096')
        for letter in SPECIAL_LETTERS:
            self.assertGreaterEqual(letters[letter], 100 // share, f'seed {K2_SEED}: too few masked cases with {letter!a}')
        print(f'K2 sieve, share {share}: threshold -1 {lowered}; long, default threshold {long}', file=sys.stderr)
        for name, tally in (('short', short), ('long', long), ('threshold -1', lowered)):
            self.assertEqual(tally.refused(), {}, f'{name}, seed {K2_SEED}')
        self.assertGreater(lowered.paths['sieve'], sum(total.values()) // 3, f'seed {K2_SEED}: the sieve hardly ran: {dict(lowered.paths)}')
        self.assertGreater(long.paths['sieve'], 0, f'seed {K2_SEED}: no long case finished with the sieve: {dict(long.paths)}')
        if share == 1:
            self.assertEqual(lowered.missing_stages(), {}, f'seed {K2_SEED}: stages below the floor, {lowered}')
            for reason in ('full:letters', 'full:csi', 'full:digest'):   # the rare parts that turn the sieve off are in the long texts
                self.assertGreater(long.paths[reason], 0, f'seed {K2_SEED}: no long case with {reason}')
        return changed, total

    def test_random_cases(self):
        changed, total = self.run_cases(F0_ENVIRONMENT, 1)
        self.assertGreaterEqual(sum(total.values()), 20000)
        for name, _make, count, least in F0_GENERATORS:
            with self.subTest(group=name):
                self.assertEqual(total[name], count)
                self.assertGreaterEqual(changed[name], least, f'seed {K2_SEED}: the group {name!r} is close to vacuous')

    def test_random_cases_with_secrets_that_are_parts_of_the_mask(self):
        changed, total = self.run_cases(F0_MASK_ENVIRONMENT, 8)
        self.assertGreater(sum(changed.values()), sum(total.values()) // 2)

    def test_random_markdown_sources(self):
        """`redact_markdown_source`, a stream of its own. `beyond` counts the cases where the search form changed what `redact` gives."""
        rng = random.Random(f'{K2_SEED}/markdown')
        changed, beyond, total, started = 0, 0, 0, time.perf_counter()
        tally = PathTally()

        with clean_environment(), linear.the_variant(), sieve_counting() as paths:
            secrets = common._environment_secrets()
            for index in range(K2_MARKDOWN_CASES):
                value = markdown_case(rng)
                expected = frozen.redact_markdown_source(value, secrets)
                if common.redact_markdown_source(value) != expected:
                    self.fail_with_example(value, common.redact_markdown_source, lambda text: frozen.redact_markdown_source(text, secrets),
                                           f'redact_markdown_source, seed {K2_SEED}, case {index}')
                tally.take(paths)
                with sieve_threshold(-1):
                    if common.redact_markdown_source(value) != expected:
                        self.fail_with_example(value, common.redact_markdown_source, lambda text: frozen.redact_markdown_source(text, secrets),
                                               f'redact_markdown_source with the sieve, seed {K2_SEED}, case {index}')
                    tally.take(paths)
                total += 1
                changed += expected != value
                beyond += expected != frozen.redact(value, secrets)
        print(f'\nK2 markdown: seed {K2_SEED}, {total} cases, {time.perf_counter() - started:.1f} s, changed {changed}, '
              f'beyond redact {beyond}', file=sys.stderr)
        print(f'K2 markdown sieve: {tally}', file=sys.stderr)
        self.assertEqual(tally.refused(), {}, f'seed {K2_SEED}')
        self.assertGreater(tally.paths['sieve'], total // 2, f'seed {K2_SEED}: the sieve hardly ran: {dict(tally.paths)}')
        self.assertGreaterEqual(total, 5000)
        self.assertGreaterEqual(beyond, 2000, f'seed {K2_SEED}: the search form of the source is close to vacuous')

    def test_random_cases_without_environment_secrets(self):
        changed, total = self.run_cases({}, 8)
        self.assertGreater(sum(changed.values()), sum(total.values()) // 3)


# --------------------------------------------------------------------------- K6a: the counters themselves


class SieveCountersTest(unittest.TestCase):
    """The threshold and the counters that K1 and K2 rely on, and that their floors fail when the sieve does not run."""

    def run_redact(self, text):
        """The tally of one `redact`, whose text is the one of the frozen copy."""
        with sieve_counting() as paths:
            self.assertTrue(common.redact(text) == frozen.redact(text, []), 'differs from the frozen copy')
            tally = PathTally()
            tally.take(paths)
        self.assertEqual(tally.refused(), {})
        return tally

    def test_the_tally_refuses_the_other_search_and_a_sieve_without_one(self):
        """The control of the demand of step R: these counters are red, those of the variant of the run are not."""
        other = 'python' if linear.FINDER == 'native' else 'native'
        for name, counts, red in (('the search of the run', {('finder', linear.FINDER): 2, ('path', 'sieve'): 1}, False),
                                  ('the other search', {('finder', other): 1, ('path', 'full:fuse'): 1}, True),
                                  ('one search of two', {('finder', linear.FINDER): 1, ('finder', other): 1, ('path', 'sieve'): 1}, True),
                                  ('no search', {('path', 'sieve'): 1}, True)):
            with self.subTest(case=name):
                tally = PathTally()
                tally.take(Counter(counts))
                self.assertEqual('finders' in tally.refused(), red)

    def test_a_text_up_to_the_threshold_is_short(self):
        self.assertEqual(mask_sieve.THRESHOLD, 4096)
        self.assertIsNone(mask_sieve.COUNTS)
        head = 'pass' + 'word=' + F0_VALUE + '\n'
        with clean_environment({}), linear.the_variant():
            for length, path in ((4096, 'short'), (4097, 'sieve')):
                with self.subTest(length=length):
                    self.assertEqual(set(self.run_redact(head + 'x' * (length - len(head))).paths), {path})

    def test_every_windowed_stage_is_counted_only_when_the_sieve_runs(self):
        rng = random.Random(K2_SEED)
        sieved_tally, full_tally = PathTally(), PathTally()
        with clean_environment({}), linear.the_variant():
            for stage in WINDOWED_STAGES:
                with self.subTest(stage=stage):
                    text = PROSE + stage_text(rng, stage) + ' y\n' + PROSE   # no match at the end of a window: no safety net
                    tally = self.run_redact(text)
                    self.assertEqual((set(tally.paths), tally.stages[stage]), ({'sieve'}, 1), str(tally))
                    sieved_tally.stages.update(tally.stages)
                    with sieve_threshold(10 ** 9):
                        tally = self.run_redact(text)
                    self.assertEqual((set(tally.paths), sum(tally.stages.values())), ({'short'}, 0), str(tally))
                    full_tally.stages.update(tally.stages)
        self.assertEqual(sieved_tally.missing_stages(1), {})
        self.assertEqual(set(full_tally.missing_stages(1)), set(WINDOWED_STAGES))   # the control: without the sieve the floors fail

    def test_what_turns_the_sieve_off_is_counted_by_its_reason(self):
        response = 'response="' + F0_VALUE + '"'
        with clean_environment({}), linear.the_variant():
            for reason, part in (('full:letters', 'a \u0130 b'), ('full:csi', 'a \x1b b'),
                                 ('full:digest', F0_AUTH + ': Digest username="x", ' + response)):
                with self.subTest(reason=reason):
                    tally = self.run_redact(PROSE + part + '\n' + PROSE)
                    self.assertEqual(set(tally.paths), {reason})
                    self.assertEqual(sum(tally.stages.values()), 0)


if __name__ == '__main__':
    unittest.main()
