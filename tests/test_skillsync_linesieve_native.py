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
import tmp_paths  # noqa: E402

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


# R1 S6 review M1: identities and every mode of the CLI with the real wheel. All terms are SYNTHETIC (no real names).
IDENTITY = """schema: 1
layer: foreign-x
terms:
  - {term: Zorblex Quanta, kind: org}
  - {term: Vex, kind: project}
  - {term: qTrollo, kind: domain}
  - {term: Brimvale, kind: person, case: sensitive}
  - {term: Tangoz, kind: domain-term, match: whole}
"""
PLANTED = [   # (line, an identity is found there): the behaviour of the full scan (`SKILLSYNC_NATIVE=0`), the wheel must keep it
    ('meet Zorblex Quanta today', True), ('zorblex-quanta.cfg', True), ('ZorblexQuanta()', True), ('zorblexowi to powiedz', False), ('Tangozem dalej', True),
    ('the Vex tool', True), ('vex is lower', False), ('call qTrollo now', True), ('qTrolloService', True), ('q Trollo apart', False),
    ('Brimvale wrote', True), ('brimvale lower', False), ('see Tangoz.', True), ('Tangozy inside', True), ('xZorblex', False),
    ('Zorbléx Quänta folded', True), ('no hit here at all', False), ('ZORBLEX QUANTA', True),
]


def write_identity(directory):
    path = Path(directory) / 'identity.yaml'
    path.write_text(IDENTITY, encoding='utf-8')
    return path


@NEEDS_NATIVE
class WheelIdentityTests(unittest.TestCase):
    """The identity matcher (loose, glued, exact, case-sensitive, whole, Polish suffixes, folded spellings) through the sieve of the wheel."""

    def scan(self, mode, items, identity):
        with mock.patch.dict('os.environ', {ENV: mode}):
            prepared = leakguard.prepare(target=None, identity_files=[identity])
            return leakguard.scan_texts(items, prepared)

    def test_every_planted_form_is_found_the_same_way_with_the_wheel(self):
        import tempfile
        with tempfile.TemporaryDirectory(prefix='sieve-identity-') as tmp:
            identity = write_identity(tmp)
            filler = ['plain line', 'another plain line', 'x' * 200]
            for line, expected in PLANTED:
                text = '\n'.join(filler + [line] + filler)
                reports = {mode: self.scan(mode, [('docs/a.md', text)], identity) for mode in ('0', '1')}
                with self.subTest(line=line):
                    self.assertEqual(json.dumps(reports['1'], sort_keys=True), json.dumps(reports['0'], sort_keys=True))
                    hit = any(item['location'].startswith(f'{len(filler) + 1}:') for item in reports['1']['findings'])
                    self.assertEqual(hit, expected, reports['1']['findings'])

    def test_the_sieve_holds_the_literals_of_the_identities(self):
        import tempfile
        with tempfile.TemporaryDirectory(prefix='sieve-identity-') as tmp:
            with mock.patch.dict('os.environ', {ENV: '1'}):
                scanner = leakguard.prepare(target=None, identity_files=[write_identity(tmp)]).scanner()
                given = []
                real = linesieve.LineSieve.create.__func__
                with mock.patch.object(linesieve.LineSieve, 'create', classmethod(lambda cls, literals, environ=None: given.append(literals) or real(cls, literals, environ))):
                    sieve = scanner._sieve()
                identity = scanner.matcher.sieve_literals()
        # the identities give their own literals, the sieve gets them on top of the rules, and the wheel builds a spec from the whole set
        self.assertTrue(identity)
        self.assertEqual(len(given), 1)
        self.assertLessEqual(set(identity), given[0])
        self.assertIsNotNone(sieve._spec)


@NEEDS_NATIVE
class WheelCliModesTests(unittest.TestCase):
    """`skillsync leakcheck` in every mode on a temporary repository: the JSON report with `SKILLSYNC_NATIVE=1` equals the one with `0`."""
    CLI = Path(__file__).resolve().parents[1] / 'skillsync'

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory(prefix='sieve-cli-')
        self.root = Path(self.tmp.name) / 'repo'
        self.root.mkdir()
        self.identity = write_identity(self.tmp.name)
        # no GIT_* of the caller (a hook sets GIT_DIR, GIT_INDEX_FILE): git must work on the temporary repository only
        self.env = {**{k: v for k, v in __import__('os').environ.items() if not k.startswith('GIT_')}, 'GIT_CONFIG_GLOBAL': __import__('os').devnull, 'GIT_CONFIG_NOSYSTEM': '1',
                    'GIT_AUTHOR_NAME': 'Test', 'GIT_AUTHOR_EMAIL': 'test' + AT + 'example.test', 'GIT_COMMITTER_NAME': 'Test',
                    'GIT_COMMITTER_EMAIL': 'test' + AT + 'example.test'}
        self.git('init', '-q', '-b', 'main')
        self.commit('README.md', 'plain start\n', 'start')
        self.base = self.git('rev-parse', 'HEAD').strip()
        body = '\n'.join(line for line, _ in PLANTED) + '\nsee ' + HOME + '/alice/x\nmail a' + AT + 'b.org\n'
        self.commit('docs/a.md', body, 'docs: Zorblex Quanta notes')
        self.commit('src/qTrollo.py', 'x = 1\n', 'code')
        (self.root / 'docs' / 'staged.md').write_text('staged Brimvale line\n', encoding='utf-8')
        self.git('add', 'docs/staged.md')
        (self.root / 'notes.txt').write_text('worktree vex and Vex and ' + HOME + '/bob/y\n', encoding='utf-8')
        self.text = Path(self.tmp.name) / 'pr.txt'
        self.text.write_text('PR body: Tangoz. and ZorblexQuanta and ' + 'Generated ' + 'with Claude\n', encoding='utf-8')

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        import subprocess
        return subprocess.run(['git', *args], cwd=self.root, env=self.env, capture_output=True, text=True, check=True, timeout=30).stdout

    def commit(self, name, text, message):
        path = tmp_paths.descend(self.root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        self.git('add', name)
        self.git('commit', '-q', '-m', message)

    def report(self, native, *mode):
        import subprocess
        done = subprocess.run([sys.executable, str(self.CLI), 'leakcheck', str(self.root), *mode, '--no-config', '--identity', str(self.identity),
                               '--json'], cwd=self.root, env={**self.env, ENV: native}, capture_output=True, text=True, timeout=120)
        self.assertNotIn('Traceback', done.stderr)
        return done.returncode, json.loads(done.stdout)

    def test_every_mode_gives_the_same_report(self):
        for mode in ((), ('--staged',), ('--range', f'{self.base}..HEAD'), ('--history',), ('--text', str(self.text))):
            with self.subTest(mode=mode):
                plain, native = self.report('0', *mode), self.report('1', *mode)
                self.assertEqual(native, plain)
                self.assertEqual(native[1]['status'], 'FAIL', native[1])
                self.assertTrue(native[1]['findings'])


if __name__ == '__main__':
    unittest.main()
