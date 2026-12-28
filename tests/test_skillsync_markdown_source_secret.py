"""CORE-2111-PEM M3 (review M12 r2, M2-1): the Markdown routes of the Cockpit mask the SOURCE of a document (`doctext.read_masked`) before
they render it. A secret of the environment that Markdown markers split (`` `ab`cd ``, `ab*cd*`, `ab_cd`, `ab~~cd`) is not one piece in the
source: a shorter secret would hide only its own part and the rest of a longer one would reach the text and the id of a heading.

Every secret is composed at run time from pieces: no literal that looks like a secret stands in this file."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from skillsync_workflow import common, doctext  # noqa: E402
from skillsync_workflow.common import redact  # noqa: E402
from tests import test_skillsync_dashboard_server as base  # noqa: E402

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
            'strike': f'~~{SHORT}~~{TAIL}', 'hidden character too': f'**{SHORT}**\u200b{TAIL[:3]}\ufe0f{TAIL[3:]}'}


def one_secret():
    return {'stars': (PLAIN, split(PLAIN, '*', '*')), 'code spans': (PLAIN, split(PLAIN, '`', '`')),
            'strike': (PLAIN, split(PLAIN, '~~', '~~')), 'underscores': (PLAIN, split(PLAIN, '_', '_')),
            'heading': (PLAIN, '## x ' + split(PLAIN, '**', '**')),
            'own markers, plain': (MARKED, MARKED), 'own markers, split by others': (MARKED, split(MARKED, '`', '`')),
            'own markers, in a heading': (MARKED, '## ' + split(MARKED, '**', '**')),
            'own markers, one dropped': (MARKED, MARKED.replace('_', '**')),
            'own markers, first piece in code': (MARKED, f'`{MARKED[:4]}`{MARKED[4:]}')}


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

    def test_control_a_secret_of_markers_only_hides_nothing_else(self):
        self.environment('*' * 9, 'a' + '_' * 8 + 'b')
        text = 'ab a*b *c* ab_\n'
        self.assertEqual(self.read(text), text)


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
