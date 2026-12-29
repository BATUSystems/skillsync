"""Differential test of the masking (CORE-2700-PERFPY, K3): `common._mask_text` and `common.redact` give exactly the same text as the frozen
copy from before the speed-up (`perfpy_reference`), plus the contract of `common.secrets_scope()` (environment secrets read once per command).

`SieveMutantsAreSeen` builds keyword sieves over the frozen substitutions: the right one is equal on the corpus, every wrong one differs.

Keys, values and addresses are composed at run time: no literal that looks like a secret stands in this file.
"""
import contextvars
import os
import random
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import perfpy_reference as reference  # noqa: E402
from skillsync_workflow import common  # noqa: E402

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
        """A sieve states what every match of its pattern holds. A changed pattern fails here: check its sieve in `common._mask_text`,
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


if __name__ == '__main__':
    unittest.main()
