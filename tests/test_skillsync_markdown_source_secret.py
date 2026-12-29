"""CORE-2111-PEM M3 (review M12 r2, M2-1): the Markdown routes of the Cockpit mask the SOURCE of a document (`doctext.read_masked`) before
they render it. A secret of the environment that Markdown markers split (`` `ab`cd ``, `ab*cd*`, `ab_cd`, `ab~~cd`) is not one piece in the
source: a shorter secret would hide only its own part and the rest of a longer one would reach the text and the id of a heading.

Every secret is composed at run time from pieces: no literal that looks like a secret stands in this file."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from skillsync_workflow import common, doctext  # noqa: E402
from skillsync_workflow.common import redact  # noqa: E402
from tests import test_skillsync_dashboard_server as base  # noqa: E402


sys.path.insert(0, str(Path(__file__).resolve().parent))   # tests/: secret_env
from secret_env import clean_environ  # noqa: E402


def setUpModule():
    """MASK-TESTENV: the module runs without the secrets of the machine (`tests/secret_env.py`); its own patches of `os.environ` add to that."""
    patcher = clean_environ()
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


SHORT = 'Qw7' + 'eR4tY9' + 'u1'                                  # 11 characters
TAIL = 'Kk3M' + 'n8Rt'
LONG = SHORT + TAIL                                              # SHORT is its prefix
PLAIN = 'Hd6' + 'fJ2kL9' + 'pZ4x'                                # 13 characters, no marker
MARKED = 'Vb5' + '_' + 'Nm2Qa' + '*' + 'Zx8Wc' + '~' + 'Ty4Gh'   # holds markers of its own

PAIR = (SHORT, LONG)


def split(secret, *markers):
    """`secret` with the markers put inside, at equal distances."""
    step = len(secret) // (len(markers) + 1)
    pieces = [secret[number * step:(number + 1) * step] for number in range(len(markers))]
    pieces.append(secret[len(markers) * step:])
    return ''.join(piece + marker for piece, marker in zip(pieces, [*markers, '']))


def two_nodes():
    """The pair of the review: the shorter secret stands whole in one inline element, the rest of the longer one after it."""
    return {'code span': f'`{SHORT}`{TAIL}', 'heading': f'## {SHORT}**{TAIL}**', 'emphasis': f'*{SHORT}*{TAIL}',
            'strike': f'~~{SHORT}~~{TAIL}', 'hidden character too': f'**{SHORT}**\u200b{TAIL[:3]}\ufe0f{TAIL[3:]}',
            # review M123 r1, M3-1: the renderer strips the content of a code span, so white space at its edges joins the text too
            'code span, space before the closing tick': f'`{SHORT} `{TAIL}', 'code span, space after the opening tick': f'{SHORT}` {TAIL}`',
            'code span, line wrapped inside': f'`{SHORT}\n`{TAIL}', 'heading, code span with spaces': f'## `  {SHORT}  `{TAIL}',
            # review M123 r2, M-B: the renderer drops the prefix of a quoted line and joins the lines of the quote
            'quote, code span wrapped': f'> `{SHORT}\n> `{TAIL}', 'nested quote, code span wrapped': f'> > `{SHORT}\n> >  `{TAIL}',
            'quote, space after the opening tick': f'> {SHORT}`\n> {TAIL}`',
            # review M123 r3, R3-1: a lone CR ends a line for the renderer, and it strips any white space around the quote mark
            'quote, lone CR': f'> `{SHORT}\r> `{TAIL}`', 'quote, no-break space before the mark': f'> `{SHORT}\n\u00a0> `{TAIL}`',
            'quote, form feed before the mark': f'> `{SHORT}\n\x0c> `{TAIL}`',
            'nested quote, no-break space between the marks': f'>\u00a0> `{SHORT}\n>\u00a0> `{TAIL}`',
            # review M123 r3, R3-n2: an autolink drops its angle brackets
            'autolink': f'<https://example.invalid/{SHORT}>{TAIL}'}


def one_secret():
    return {'stars': (PLAIN, split(PLAIN, '*', '*')), 'code spans': (PLAIN, split(PLAIN, '`', '`')),
            'strike': (PLAIN, split(PLAIN, '~~', '~~')), 'underscores': (PLAIN, split(PLAIN, '_', '_')),
            'heading': (PLAIN, '## x ' + split(PLAIN, '**', '**')),
            'own markers, plain': (MARKED, MARKED), 'own markers, split by others': (MARKED, split(MARKED, '`', '`')),
            'own markers, in a heading': (MARKED, '## ' + split(MARKED, '**', '**')),
            'own markers, one dropped': (MARKED, MARKED.replace('_', '**')),
            'own markers, first piece in code': (MARKED, f'`{MARKED[:4]}`{MARKED[4:]}'),
            'code span with spaces at its edge': (PLAIN, f'`{PLAIN[:6]} `{PLAIN[6:]}'),
            # review M123 r2, m-A: the renderer strips Unicode white space at the edges of a code span too
            'code span, no-break space at its edge': (PLAIN, f'`{PLAIN[:6]}\u00a0`{PLAIN[6:]}'),
            'code span, ideographic space at its edge': (PLAIN, f'`{PLAIN[:6]}\u3000`{PLAIN[6:]}')}


class Leaks(unittest.TestCase):

    def assert_no_piece(self, payload, secrets):
        """No window of 6 characters of a secret (with its markers or without them), in any case of the letters."""
        lowered = payload.lower()
        for secret in secrets:
            for form in (secret, secret.translate(str.maketrans('', '', '`*_~'))):
                for start in range(len(form) - 5):
                    # no assertNotIn: its message would print the value
                    self.assertFalse(form[start:start + 6].lower() in lowered, f'a piece of a secret stays (offset {start})')

    def environment(self, *secrets):
        patch = mock.patch.dict(os.environ, {f'MDSOURCE_{index}_TOKEN': secret for index, secret in enumerate(secrets)})
        patch.start()
        self.addCleanup(patch.stop)


class ReadMasked(Leaks):

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='markdown-source-secret-')
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'doc.md'
        absent = mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': str(Path(directory.name) / 'absent.yaml')})
        absent.start()
        self.addCleanup(absent.stop)
        self.addCleanup(setattr, common, '_REDACT_ENV_CACHE', (None, frozenset()))
        common._REDACT_ENV_CACHE = (None, frozenset())

    def read(self, text):
        self.path.write_bytes(text.encode('utf-8'))
        return doctext.read_masked(self.path)

    def test_a_shorter_secret_in_one_element_does_not_open_the_longer_one(self):
        for secrets in (PAIR, PAIR[::-1]):
            self.environment(*secrets)
            for name, text in two_nodes().items():
                with self.subTest(name, first=len(secrets[0])):
                    result = self.read(f'a\n\n{text}\n\nz\n')
                    self.assert_no_piece(result, secrets)
                    self.assertFalse(TAIL[:4] in result, 'the tail of the longer secret stays')
                    self.assertIn('[REDACTED]', result)

    def test_one_secret_split_by_markers(self):
        for name, (secret, text) in one_secret().items():
            with self.subTest(name):
                self.environment(secret)
                result = self.read(f'a {text} z\n')
                self.assert_no_piece(result, [secret])
                self.assertIn('[REDACTED]', result)
                self.assertTrue(result.startswith('a ') and result.endswith(' z\n'), 'the text around the secret is gone')

    def test_a_secret_with_white_space_next_to_a_mark(self):
        """Review M123 r2, M-A: white space of the secret itself stands next to a mark, which the renderer keeps (outside a code span) or drops
        (at the edge of one); the secret is found either way, alone and as the longer one of a pair."""
        spaced = PLAIN[:5] + ' ' + PLAIN[5:9] + ' ' + PLAIN[9:]
        for text in (f'{spaced[:5]} `{spaced[6:10]}` {spaced[11:]}', f'*{spaced[:5]}* {spaced[6:]}', f'`{spaced[:5]} `{spaced[6:]}'):
            with self.subTest(text=len(text)):
                self.environment(spaced)
                result = self.read(f'a {text} z\n')
                self.assert_no_piece(result, [spaced, PLAIN])
                self.assertTrue(result.startswith('a ') and result.endswith(' z\n'), 'the text around the secret is gone')
        longer = SHORT + ' ' + TAIL
        for secrets in ((SHORT, longer), (longer, SHORT)):
            self.environment(*secrets)
            # review M123 r3, R3-2: without any mark the renderer still joins the lines of a paragraph and of a quote
            for text in (f'`{SHORT}` {TAIL}', f'**{SHORT}** {TAIL}', f'{SHORT} `{TAIL}`', f'{SHORT}\n{TAIL}', f'> {SHORT}\n> {TAIL}'):
                with self.subTest(text=text.replace(SHORT, 'S').replace(TAIL, 'T'), first=len(secrets[0])):
                    result = self.read(f'a\n\n{text}\n\nz\n')
                    self.assertFalse(TAIL[:4] in result, 'the tail of the longer secret stays')
                    self.assert_no_piece(result, [SHORT])

    def test_linear_on_long_white_space(self):
        """Review M123 r2, m-B: a long run of white space that no backtick ends (and a long line that no quote mark starts) costs linear time."""
        import time
        self.environment(PLAIN)
        text = f'`{PLAIN[:6]}`{PLAIN[6:]}' + ' ' * 200_000 + 'x\n' + ' ' * 200_000 + 'y\n'
        started = time.monotonic()
        result = self.read(text)
        self.assertLess(time.monotonic() - started, 10, 'the mask is not linear')
        self.assertIn('[REDACTED]', result)
        self.assert_no_piece(result[:100], [PLAIN])

    def test_only_the_secret_and_the_markers_inside_it_are_replaced(self):
        self.environment(PLAIN)
        self.assertEqual(self.read(f'# a_b\n\n*c* **{split(PLAIN, "*", "`")}** d_e\n'), '# a_b\n\n*c* **[REDACTED]** d_e\n')

    def test_marks_at_the_ends_of_a_secret_are_masked_with_it(self):
        """The search without the marks does not see the first and the last character of such a secret: the search in the source as it is does."""
        secret = '_*' + PLAIN + '*_'
        self.environment(secret)
        self.assertEqual(self.read(f'a {secret} z\n'), 'a [REDACTED] z\n')

    def test_control_text_without_secrets_reads_as_redact(self):
        self.environment(*PAIR, PLAIN, MARKED)
        texts = ('# T *a* _b_ ~~c~~ `d`\n\n- snake_case * 2\n\n| a | b |\n|---|---|\n',
                 f'password: **{"hunter" + "2x"}** and `token={"abc" + "def123"}`\n',
                 'zero\u200bwidth *x* and pass\u200bword: value_1\n', 'plain text\n', '')
        for number, text in enumerate(texts):
            with self.subTest(number=number):
                self.assertEqual(self.read(text).encode('utf-8'), redact(text).encode('utf-8'))

    def test_control_unsplit_secrets_read_as_redact(self):
        self.environment(*PAIR, MARKED)
        text = f'# *T* {SHORT}\n\n`{LONG}` _x_ {MARKED} **y**\n'
        self.assertEqual(self.read(text), '# *T* [REDACTED]\n\n`[REDACTED]` _x_ [REDACTED] **y**\n')
        self.assertEqual(self.read(text), redact(text))

    def test_control_a_short_form_without_markers_is_not_searched(self):
        """Review M123 r1, m3-1: a secret whose form without the marks is shorter than `SECRET_MIN_LENGTH` (here 4 letters of 8 characters)
        would hide every occurrence of an ordinary word (D6); it is still found whole in the source."""
        secret = '__' + 'ro' + 'ot' + '__'
        self.environment(secret)
        self.assertEqual(self.read('the root of *x* and the rooted tree\n'), 'the root of *x* and the rooted tree\n')
        self.assertEqual(self.read(f'a {secret} *z*\n'), 'a [REDACTED] *z*\n')

    def test_control_the_threshold_of_a_form(self):
        """Review M123 r4, R4-n1: a form of 7 characters is not searched for, a form of 8 is (`SECRET_MIN_LENGTH`)."""
        seven, eight = '`' + PLAIN[:3] + ' ' + PLAIN[3:7] + '`', '`' + PLAIN[:4] + ' ' + PLAIN[4:8] + '`'
        self.environment(seven)
        self.assertEqual(self.read(f'*{PLAIN[:7]}* z\n'), f'*{PLAIN[:7]}* z\n')
        self.environment(eight)
        self.assertEqual(self.read(f'*{PLAIN[:8]}* z\n'), '*[REDACTED]* z\n')

    def test_control_a_secret_of_markers_only_hides_nothing_else(self):
        self.environment('*' * 9, 'a' + '_' * 8 + 'b')
        text = 'ab a*b *c* ab_\n'
        self.assertEqual(self.read(text), text)


class SearchForm(unittest.TestCase):
    """Q9 (cost of the form, decision 28.12 22:17): `_search_form` is exactly the characters at the positions `redact_markdown_source` maps
    back through (`common._kept_positions`), so a span found in the form maps to the right characters of the source; both equal the definition
    below (hidden characters, the marks and white space dropped); and the form equals the first version (`str.translate`), so the faster way
    to drop the marks changes nothing."""

    @staticmethod
    def kept(text):
        """The definition, written out here: a change of `_kept_positions` alone makes the test red."""
        return ''.join(char for char in text if char not in '`*_~<>' and not char.isspace()
                       and not (unicodedata.category(char) == 'Cf' or common._INVISIBLE.fullmatch(char)))

    @staticmethod
    def positions(text):
        return ''.join(text[position] for position in common._kept_positions(text))

    @staticmethod
    def first_version(text):
        return ''.join(common._without_format_characters(text).translate(str.maketrans('', '', '`*_~<>')).split())

    def test_every_code_point(self):
        """Every code point, each between two letters, in one text; and a choice of them alone."""
        text = 'a'.join(chr(point) for point in range(0x110000))
        self.assertEqual(common._search_form(text), self.kept(text))
        self.assertEqual(self.positions(text), self.kept(text))
        self.assertEqual(common._search_form(text), self.first_version(text))
        for point in (*range(0x80), 0xa0, 0xad, 0x34f, 0x200b, 0x2028, 0x3000, 0xfe0f, 0xfeff, 0xe0041, 0xe0100, 0xd800):
            with self.subTest(point=hex(point)):
                self.assertEqual(common._search_form(chr(point)), self.kept(chr(point)))
                self.assertEqual(self.positions(chr(point)), self.kept(chr(point)))

    def test_random_texts(self):
        seed = int.from_bytes(os.urandom(4), 'big')
        generator = __import__('random').Random(seed)
        alphabet = ('ab' + 'Z9' + '`*_~<>' + ' \t\n\r\x0b\x0c\x1c\x85' + '\u00a0\u2028\u3000' + '\u00ad\u200b\u202e\ufeff\u034f\ufe0f'
                    + '\U000e0041\U000e0100' + 'ąśŻ' + 'ß' + '\U0001f600' + '\\|[]()#>')
        for _case in range(3000):
            text = ''.join(generator.choice(alphabet) for _ in range(generator.randrange(0, 60)))
            form = common._search_form(text)
            self.assertEqual(form, self.kept(text), f'seed={seed} text={text!r}')
            self.assertEqual(self.positions(text), form, f'seed={seed} text={text!r}')
            self.assertEqual(form, self.first_version(text), f'seed={seed} text={text!r}')


class CockpitRoutes(Leaks, base.ProjectCase):
    """End to end: the answer of `/api/doc` (`Board.doc`) and of the status (`Board.status`: `## Wynik` as `result.html`, checkpoints)."""

    def setUp(self):
        base.ProjectCase.setUp(self)
        self.environment(*PAIR, PLAIN, MARKED)

    def body(self):
        parts = [*two_nodes().values(), *(text for _secret, text in one_secret().values())]
        return '\n\n'.join(parts)

    def test_the_document_route(self):
        rel = 'docs/plans/zzz-markdown-source.md'
        (self.root / rel).write_text(f'# Report\n\nStatus: draft\n\n{self.body()}\n', encoding='utf-8', newline='\n')
        doc = self.board.doc(rel)
        self.assertIsNotNone(doc)
        payload = json.dumps(doc, ensure_ascii=False)
        self.assert_no_piece(payload, (*PAIR, PLAIN, MARKED))
        self.assertIn('[REDACTED]', doc['html'])

    def test_the_step_result_route(self):
        plan = self.root / base.PLAN
        text = plan.read_text(encoding='utf-8')
        self.assertNotIn('\n## Wynik', text)
        plan.write_text(f'{text}\n## Wynik\n\n`{SHORT}`{TAIL}\n\n### {SHORT}**{TAIL}**\n\n- {split(PLAIN, "*", "*")}\n'
                        f'- {split(MARKED, "`", "`")}\n', encoding='utf-8', newline='\n')
        log = self.root / base.RUN / 'checkpoints.md'
        with log.open('a', encoding='utf-8', newline='\n') as handle:
            handle.write(f'- 23:50 zrobione: S1 `{SHORT}`{TAIL} {split(PLAIN, "_", "_")}\n')
        status = self.board.status()
        self.assertIn('[REDACTED]', status['result']['html'])
        self.assertIn('[REDACTED]', json.dumps(status['run']['checkpoints'], ensure_ascii=False))
        self.assert_no_piece(json.dumps(status, ensure_ascii=False), (*PAIR, PLAIN, MARKED))

    def test_control_a_document_without_secrets_keeps_its_markdown(self):
        rel = 'docs/plans/zzz-markdown-plain.md'
        (self.root / rel).write_text('# Report\n\n## a **b** `c_d` ~~e~~\n\n*f* snake_case\n', encoding='utf-8', newline='\n')
        rendered = self.board.doc(rel)['html']
        for piece in ('<strong>b</strong>', '<code>c_d</code>', '<del>e</del>', '<em>f</em>', 'snake_case', 'id="md-a-b-c-d-e"'):
            self.assertIn(piece, rendered)
        self.assertNotIn('[REDACTED]', rendered)


if __name__ == '__main__':
    unittest.main()
