"""CORE-2000-REGEX: the secret scans and the URL mask stay linear on a very long word (their input comes from the network), and answer exactly as the
patterns they replace.

Two parts: a time limit on hostile inputs of 100 000 characters, and a differential check on a corpus (fixed cases plus a seeded random one) against
the former patterns, copied here as the reference."""
import os
import random
import re
import tempfile
import time
import unittest
from collections import Counter
from contextlib import contextmanager
from unittest import mock

from skillsync_workflow import common, feedback, layers, linesieve, mask_sieve, prototype, secret_words
from skillsync_workflow.common import redact

# CORE-2120-RMASK, step R: the variant of the search for lines that a run of the masking must take, every time. Read at import, before any test
# clears the environment. `SKILLSYNC_NATIVE=1` without the wheel still expects the native one, so that such a run fails instead of passing.
OUTER_SWITCH = os.environ.get(linesieve.ENV)
FINDER = 'native' if OUTER_SWITCH != '0' and (OUTER_SWITCH == '1' or linesieve._load() is not None) else 'python'


@contextmanager
def the_variant():
    """The switch of the run inside a cleared environment; the native sieve of the process is forgotten on both sides."""
    with mock.patch.dict(os.environ, {} if OUTER_SWITCH is None else {linesieve.ENV: OUTER_SWITCH}):   # secrets-guard: clean (every caller has cleared the environment)
        mask_sieve.reset()
        try:
            yield
        finally:
            mask_sieve.reset()


SIZE = 100_000
# one second at SIZE is the goal on a workstation (measured: under 0.2 s); the limit leaves room for a slow runner. The shapes with a prefix run at
# twice the size, so that a quadratic search shows up even with a small constant.
LIMIT_S = 3.0
PREFIXED = (("-----BEGIN ", "PRIVATE " "KEY"), ("-----BEGIN ", "A "), ("https://", "a:"), ("http://", ":"), ("ssh://", "a:"), ("a://", "a:@"),
            ("://", "a"), ("token", "a."), ("secret_key", "-a"), ("_pat", "."), ("pwd", "-pwd"), ("eyJ", "-eyJ"), ("eyJ", "."), ("eyJ", "eyJ"), ("gh" "p_", "gh" "p_"), ("sk-", "sk-"), ("AK" "IA", "AK" "IA"), ("github" "_pat_", "a."), ("https://h/?", "a?"),
            ("Authorization: ", "a "), ("bearer ", " "), ("password=", chr(92)), ('token="', chr(92) * 2))

# a text without `@` never reaches the URL pattern of `redact` (a sieve), so these shapes also get one after a space
URL_TAIL = " @"

HOSTILE = ("a", "a.", "a-", "a+", "_pat", "-eyJ", "a:", "x-pwd", "-sk-", " ", "bearer ", "-xoxb-", ".ghp_", "-npm_", "eyJeyJ", "ghp_ghp_", "sk-sk-", "AKIA", "github_pat_", "-----BEGIN PRIVATE KEY-----", "-----BEGIN ", "a2",
           "authorization ", "https://a:", "sig=", "token", "secret.", "_pat.", "a://", "?a", "pwd", "-token-", ".eyJabcdefghij.", "eyJ-",
           "password ", "_pat ", "x=pat_pat=", "secret_", "key-")

# CORE-2120-RMASK (K6b): many lines, so that the sieve of `redact` builds and grows windows over the whole text
MULTILINE_SIZES = (100_000, 200_000)
MULTILINE = {
    "key every fourth line": "key:\na:\na:\na:\n",
    "lines ending with the word of a scheme": "x bearer\n",
    "lines ending with a key": "x password\n",
    "one long line with keys and no delimiter": "key token ",
}
# one hostile input for every windowed stage: its triggers on many lines, lines that make a window grow, nothing or little to mask
HOSTILE_BY_STAGE = {
    "url": "://\na:\n",
    "shape:ghp_": "ghp_\n\n\n\n",
    "shape:github_pat_": "github" "_pat_\n\n\n\n",
    "shape:glpat-": "glpat-\n\n\n\n",
    "shape:xoxa-": "xoxa-xoxb-\n\n\n\n",
    "shape:sk-ant-": "sk-ant-sk-proj-\n\n\n\n",
    "shape:sk-": "sk-\n\n\n\n",
    "shape:k_live_": "k_live_k_test_\n\n\n\n",
    "shape:AKIA": "AKIA\n\n\n\n",
    "shape:AIza": "AIza\n\n\n\n",
    "shape:npm_": "npm_\n\n\n\n",
    "shape:eyJ": "eyJ.\n\n\n\n",
    "shape:hooks.slack.com/services/": "hooks.slack.com/services/\n\n\n\n",
    "authorization": "authorization\n",
    "bearer": "bearer\n\n",
    "key-value": "token\n",
    "short-pairs": "pat=\n\n\n\n",
}


def repeated(unit, size):
    return (unit * (size // len(unit) + 1))[:size]


# the former patterns (v2.0.0 before CORE-2000-REGEX)
OLD_USERINFO = re.compile(r'(?i)\b([a-z][a-z0-9+.-]*://)[^/\s]*@')
OLD_URL_PASSWORD = re.compile(r'(?i:[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@)')
OLD_JWT = re.compile(r'\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}')
WORDS = r'token|secret|password|passwd|credential'
KEYS = r'api[-_]?key|access[-_]?key|private[-_]?key|secret[-_]?key'
OLD_FEEDBACK_NAME = re.compile(rf'(?i)(?<![a-z0-9])[\w.-]*(?:{WORDS}|{KEYS})[\w.-]*["\']?\s*[:=]\s*["\']?[^\s,;"\'&<>]{{8,}}')
OLD_FEEDBACK_PAT = re.compile(r'(?i)(?<![a-z0-9])[\w.-]*_pat(?!h|tern|ch)[\w.-]*(["\']?\s*[:=]\s*)(?=["\']?[^\s,;"\'&<>]{8})')
OLD_PAIR = re.compile(rf'(?i:\b[\w-]{{0,40}}(?:{WORDS}|{KEYS}|private|apikey|passw(?:or)?d|accountkey|sharedaccesskey)'
                      r'[\w-]{0,40}["\']?\s*[=:]\s*["\']?\S{6,})')
OLD_PWD = re.compile(r'(?i)\b([\w-]{0,40}pwd[\w-]{0,40})(["\']?\s*[=:]\s*)(?=["\']?\S{6})')
OLD_PRIVATE_KEY = re.compile(r'-----BEGIN [A-Z ]*PRIVATE ' r'KEY[A-Z ]*-----')
OLD_URL_CREDENTIALS = re.compile(r'(https?://)[^/@\s]+:[^/@\s]+@')
KEY_NAMES = ("token", "secret", "password", "passwd", "credential", "apikey", "api_key", "api-key", "accesskey", "access_key", "privatekey",
             "private-key", "secretkey", "secret_key", "secret-key", "private", "passwrd", "accountkey", "sharedaccesskey", "pwd")

PIECES = ("a", "B", "1", "_", "-", ".", "+", ":", "/", "//", "://", "@", " ", "  ", "\n", "=", "\"", "'", "?", "&", ",", ";", "é", "ſ",
          "http", "https", "ssh", "token", "secret", "password", "passwd", "key", "api_key", "access-key", "private", "apikey", "pwd", "PWD",
          "_pat", "_PAT", "_path", "_patch", "pat", "eyJ", "abcdefghij", "ABCDE", "zzzzz", "$(", "/ho" "me/x", "OLD_", "re.compile(", ")", "[", "]",
          "x" * 12, "q" * 38, "w" * 41,
          "-----BEGIN ", "-----", "PRIVATE " "KEY", "RSA ", "secret_key", "secret-key", "_key", "-key")


def threshold_cases():
    """Every word of the pair scans with 38-42 characters of the name before it and 35-45 after it, around the limit of 40."""
    for word in KEY_NAMES:
        for after in range(35, 46):
            yield word + "x" * after + "=abcdef"
            yield word + "_" + "x" * after + ": 'abcdef"
        for before in range(38, 43):
            yield "x" * before + word + "=abcdef"
            yield "x" * before + "-" + word + "=abcdef"
            yield "x" * before + word + "y" * 40 + "=abcdef"


def corpus():
    yield from threshold_cases()
    yield from ("https://u:p@h/x", "x https://user@host?q=1", "1https://u@h", "_a://u@h", "+a://u@h", "a://@@//b@c", "see git+ssh://k@h and a://x:y@z",
                "eyJ" + "a" * 10 + "." + "b" * 10 + "." + "c" * 5, "x-eyJ" + "a" * 10 + "." + "b" * 10 + "." + "c" * 5,
                "x_eyJ" + "a" * 10 + "." + "b" * 10 + "." + "c" * 5, "eyJ" + "a" * 9 + "." + "b" * 10 + "." + "c" * 5,
                "client_secret=abcdefgh", "a.b-token.c = 'abcdefgh'", "\"token\": \"abcdefgh\"", "token=short", "my_pat_ro:\n  abcdefgh",
                "url_pat = re.compile(zz)", "x_path=abcdefgh", "self.mypwd = f(x)", "OLD_PWD=/srv/app", "a" * 40 + "token=abcdef",
                "a" * 41 + "token=abcdef", "-----BEGIN RSA PRIVATE " "KEY-----", "-----BEGIN PRIVATE " "KEY", "-----BEGIN PRIVATE " "KEY BLOCK-----",
                "-----BEGIN A-----BEGIN PRIVATE " "KEY-----", "-----BEGIN  PRIVATE " "KEY ----", "http://a:b@h", "https://:a@h", "https://a:@h",
                "https://a::@h", "https://::a@h", "DJANGO_SECRET_KEY_PRODUCTION_EU_WEST_PRIMARY_V2_BACKUP=abc123",
                "token" + "a" * 40 + "=abcdef", "token" + "a" * 41 + "=abcdef", "a" * 30 + "-" + "a" * 20 + "pwd=abcdef")
    source = random.Random(20261127)
    for _number in range(60_000):
        yield "".join(source.choice(PIECES) for _piece in range(source.randint(1, 14)))


class SameAnswers(unittest.TestCase):
    def test_every_replaced_pattern_answers_as_before(self):
        harmless = secret_words.harmless_assignment
        checks = {   # name: (former answer, new answer); each compared on its own, so that one cannot cover for another
            "userinfo": (lambda t: OLD_USERINFO.sub(r"\1***@", t), secret_words.mask_url_userinfo),
            "url-password": (lambda t: bool(OLD_URL_PASSWORD.search(t)), secret_words.has_url_password),
            "jwt": (lambda t: bool(OLD_JWT.search(t)), secret_words.has_jwt),
            "private-key": (lambda t: bool(OLD_PRIVATE_KEY.search(t)), secret_words.has_private_key),
            "url-credentials": (lambda t: OLD_URL_CREDENTIALS.sub(r"\1[REDACTED]@", t), lambda t: common._URL_CREDENTIALS.sub(r"\1[REDACTED]@", t)),
            "feedback-name": (lambda t: bool(OLD_FEEDBACK_NAME.search(t)), feedback._has_secret_name),
            "feedback-pat": (lambda t: any(not harmless("", f.group(1), t, f.end()) for f in OLD_FEEDBACK_PAT.finditer(t)), feedback._has_pat_name),
            "prototype-pair": (lambda t: bool(OLD_PAIR.search(t)), prototype._has_pair),
            "prototype-pwd": (lambda t: any(not harmless(f.group(1), f.group(2), t, f.end()) for f in OLD_PWD.finditer(t)), prototype._has_pwd_pair),
        }
        changed = dict.fromkeys(checks, 0)
        for text in corpus():
            for name, (former, new) in checks.items():
                expected = former(text)
                if new(text) != expected:
                    self.fail(f"{name}: {text!r}: former {expected!r}")
                changed[name] += bool(expected) and expected != text
        for name, count in changed.items():   # the corpus reaches the positive answer of every check
            with self.subTest(positive=name):
                self.assertGreaterEqual(count, 2)


class LinearTime(unittest.TestCase):
    def assert_fast(self, call, inputs=None):
        """`inputs`: `(labels, text)` pairs; by default the single hostile words of `HOSTILE` and `PREFIXED`."""
        for labels, text in self.hostile_words() if inputs is None else inputs:
            with self.subTest(**labels):
                started = time.perf_counter()
                call(text)
                self.assertLess(time.perf_counter() - started, LIMIT_S)

    def hostile_words(self):
        for unit in HOSTILE:
            text = (unit * (SIZE // len(unit) + 1))[:SIZE]
            for tail in ("", "=abcdefghij", "@"):
                yield {"unit": unit, "tail": tail}, text + tail
        for prefix, unit in PREFIXED:
            text = prefix + unit * (2 * SIZE // len(unit))
            for tail in ("", URL_TAIL) if "://" in prefix else ("",):
                yield {"prefix": prefix, "unit": unit, "tail": tail}, text + tail

    def assert_fast_through_the_sieve(self, inputs):
        """`redact` on each input, and the input really goes into the sieve: it finishes there, or its safety net sends it to the full pass."""
        def call(text):
            with mock.patch.object(mask_sieve, "COUNTS", Counter()) as counts:
                redact(text)
            self.assertEqual([key for key in counts if key[0] == "error"], [])
            self.assertTrue(counts["path", "sieve"] or counts["path", "full:fuse"], f"the sieve did not run: {dict(counts)}")
            finders = {key[1]: number for key, number in counts.items() if key[0] == "finder"}
            self.assertEqual(set(finders), {FINDER}, f"another search for lines than the one of this run: {finders}")

        # no secret of the real environment, and no machine config
        absent = os.path.join(tempfile.gettempdir(), "skillsync-f0-absent-config", "config.yaml")
        with mock.patch.dict(os.environ, {"SKILLSYNC_CONFIG": absent}, clear=True), the_variant():
            self.assert_fast(call, inputs)

    def test_the_mask_of_reports_on_many_lines(self):
        self.assert_fast_through_the_sieve(({"shape": name, "size": size}, repeated(unit, size))
                                           for name, unit in MULTILINE.items() for size in MULTILINE_SIZES)

    def test_the_mask_of_reports_on_a_hostile_input_of_every_stage(self):
        stages = {name for name, _runs, _mask in common._STAGES_BEFORE_SHAPES + common._STAGES_AFTER_SHAPES}
        stages.discard("authorization-digest")   # its parameters turn the sieve off (no window)
        stages.update("shape:" + literals[0] for literals, _pattern in secret_words.TOKEN_SHAPES)
        self.assertEqual(set(HOSTILE_BY_STAGE), stages, "every windowed stage needs a hostile input")
        self.assert_fast_through_the_sieve(({"stage": stage, "size": size}, repeated(unit, size))
                                           for stage, unit in HOSTILE_BY_STAGE.items() for size in MULTILINE_SIZES)

    def test_the_prototype_scan(self):
        self.assert_fast(prototype._has_secret)

    def test_the_feedback_gate(self):
        self.assert_fast(lambda text: feedback.secret_findings([("body", text)]))

    def test_the_url_mask_of_layers(self):
        self.assert_fast(layers._mask_credentials)

    def test_the_mask_of_reports(self):
        self.assert_fast(redact)


if __name__ == "__main__":
    unittest.main()
