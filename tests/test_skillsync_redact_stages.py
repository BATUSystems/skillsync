"""CORE-2120-RMASK, F2: `common._mask_stages` gives the text of `common._mask_text` and, for every stage, the spans of what it replaced, in the
coordinates of the input of that stage (the sieve of F3 judges the matches of a stage in those coordinates).

Every secret is composed at run time from fragments: no literal that looks like a secret stands in this file (gitleaks).
"""
import random
import unittest
from collections import Counter
from pathlib import Path

import test_skillsync_redact_differential as differential

from skillsync_workflow import common

ROOT = Path(__file__).resolve().parents[1]
MASK = '[REDACTED]'
ENV = 'environment' + 'zq5523value'
VALUE = 'Hq7' + 'Lm2Zp9' + 'Xw4Rt8Kd'
ALNUM = 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0'
CSI = '\x1b[31m'
SHAPES = {
    'shape:ghp_': 'gh' + 'p_' + ALNUM,
    'shape:github_pat_': 'github' + '_pat_' + ALNUM,
    'shape:glpat-': 'glpat' + '-' + ALNUM[:20],
    'shape:xoxa-': 'xox' + 'b-' + ALNUM[:20],
    'shape:sk-ant-': 'sk' + '-ant-' + ALNUM[:20],
    'shape:sk-': 's' + 'k-' + ALNUM[:24],
    'shape:k_live_': 'sk' + '_live_' + ALNUM[:20],
    'shape:AKIA': 'AK' + 'IA' + 'ABCDEFGH12345678',
    'shape:AIza': 'AI' + 'za' + ALNUM[:32],
    'shape:npm_': 'np' + 'm_' + ALNUM[:36],
    'shape:eyJ': 'ey' + 'J' + ALNUM[:10] + '.' + ALNUM[:10] + '.' + ALNUM[:6],
    'shape:hooks.slack.com/services/': 'hooks.slack' + '.com/services/' + 'T0AB/B0CD/' + ALNUM[:12],
}
KEY_BLOCK = '-----BEGIN ' + 'PRIVATE KEY-----\n' + VALUE + '\n-----END ' + 'PRIVATE KEY-----'
AUTH = 'Author' + 'ization'
BEARER = 'Bea' + 'rer'
SECOND_ROUND = ['csi:separate', *('csi:' + name for name in SHAPES), 'csi:pem', 'csi:join']
# what the first round always takes: these shapes ask for no boundary on the left, and no mask makes a new header of a private key block
FIRST_ROUND_ONLY = {'csi:shape:AKIA', 'csi:shape:hooks.slack.com/services/', 'csi:pem'}
NAMES = ['secrets', 'url', *SHAPES, 'pem', *SECOND_ROUND, 'authorization-digest', 'authorization', 'bearer', 'key-value', 'short-pairs']


def stage_cases():
    """`{stage: (text, matched)}`: a text in which the stage replaces exactly `matched` (which stands once in the text)."""
    cases = {'secrets': (f'see {ENV} end', ENV)}
    url = 'https://bob:' + VALUE + '@'
    cases['url'] = (f'see {url}host.example.test/x', url)
    for name, token in SHAPES.items():
        cases[name] = (f'see {token} end', token)
    cases['pem'] = (f'see {KEY_BLOCK} end', KEY_BLOCK)
    digest = AUTH + ': Digest username="x", response="' + VALUE + '"'
    cases['authorization-digest'] = (f'see {digest}', digest)
    basic = AUTH + ': Basic ' + VALUE
    cases['authorization'] = (f'see {basic} end', basic)
    bearer = BEARER + ' ' + VALUE
    cases['bearer'] = (f'see {bearer} end', bearer)
    pair = 'pass' + 'word=' + VALUE
    cases['key-value'] = (f'see {pair} end', pair)
    short = 'pw' + 'd=' + VALUE
    cases['short-pairs'] = (f'see ;{short} end', short)
    return cases


def spans_of(stages):
    return {name: spans for name, _text, spans in stages}


class Stages(unittest.TestCase):
    def composed(self, text, secrets=(ENV,)):
        """Checks that the masked text is the input with the spans of every stage replaced, one stage after another; returns the stages."""
        secrets = list(secrets)
        masked, stages = common._mask_stages(text, secrets)
        self.assertEqual(masked, common._mask_text(text, secrets))
        self.assertEqual([name for name, _text, _spans in stages], NAMES)
        self.assertEqual(stages[0][1], text)
        outputs = [entry[1] for entry in stages[1:]] + [masked]
        for (name, before, spans), after in zip(stages, outputs):
            with self.subTest(stage=name, text=text[:80]):
                self.check_stage(name, before, spans, after)
        return stages

    def check_stage(self, name, before, spans, after):
        """`after` is `before` with something else at every span and the same text everywhere else."""
        edge = 0
        for start, end in spans:
            self.assertTrue(edge <= start <= end <= len(before), spans)
            self.assertTrue(start < end or name == 'csi:separate', spans)
            edge = end
        if not spans:
            self.assertEqual(after, before)
            return
        gaps = [before[low:high] for low, high in zip([0, *(end for _start, end in spans)], [*(start for start, _end in spans), len(before)])]
        self.assertTrue(after.startswith(gaps[0]), (gaps[0], after))
        at = len(gaps[0])
        for number, (start, end) in enumerate(spans):
            piece, gap, last = before[start:end], gaps[number + 1], number == len(spans) - 1
            if name == 'csi:separate':
                replacements = [after[at:at + 1]]
                self.assertTrue('\ue000' <= replacements[0], after)
            elif name == 'csi:join':
                self.assertTrue('\ue000' <= piece, piece)
                replacements = ['']
            else:
                # the head of the match that stays, the mask, and the quote or `@` that stays behind it
                mark = after.find(MASK, at)
                self.assertGreaterEqual(mark, 0, after)
                head = after[at:mark]
                self.assertTrue(piece.startswith(head), (piece, head))
                replacements = [head + MASK + piece[-1], head + MASK] if piece[-1] in '\'"@' else [head + MASK]
            for replacement in replacements:
                follows = replacement + gap
                if after[at:] == follows if last else after.startswith(follows, at):
                    at += len(follows)
                    break
            else:
                self.fail(f'{name}: the text outside the spans {spans} is not kept: {before!r} -> {after!r}')
        self.assertEqual(at, len(after))

    def test_every_stage_gives_the_exact_span_in_its_own_input(self):
        cases = stage_cases()
        self.assertEqual(sorted(cases), sorted(set(NAMES) - set(SECOND_ROUND)))
        for name, (text, matched) in cases.items():
            with self.subTest(stage=name):
                stages = self.composed(text)
                start = text.index(matched)
                expected = {other: [] for other in NAMES}
                expected[name] = [(start, start + len(matched))]
                if name == 'authorization-digest':   # the next stage reads the mask left by this one as a value and puts it back
                    expected['authorization'] = [(start, start + len(AUTH + ': Digest ' + MASK))]
                self.assertEqual(spans_of(stages), expected)

    def test_a_later_stage_counts_in_the_text_the_earlier_ones_left(self):
        pair = 'to' + 'ken=' + VALUE
        text = f'{ENV} {SHAPES["shape:ghp_"]} {pair} {pair}'
        stages = self.composed(text)
        second = f'{MASK} {SHAPES["shape:ghp_"]} {pair} {pair}'
        third = f'{MASK} {MASK} {pair} {pair}'
        inputs = {name: before for name, before, _spans in stages}
        self.assertEqual((inputs['shape:ghp_'], inputs['key-value']), (second, third))
        at = third.index(pair)
        self.assertEqual(spans_of(stages)['key-value'], [(at, at + len(pair)), (at + len(pair) + 1, at + 2 * len(pair) + 1)])

    def test_the_second_round_after_a_colour_sequence(self):
        for name in ('shape:sk-', 'shape:npm_'):
            token = SHAPES[name]
            text = CSI + token + ' ' + CSI + 'end'
            with self.subTest(stage=name):
                stages = self.composed(text)
                spans, inputs = spans_of(stages), {stage: before for stage, before, _spans in stages}
                first, second = len(CSI), len(CSI + token + ' ' + CSI)
                self.assertEqual(spans['csi:separate'], [(first, first), (second, second)])
                separator = inputs['csi:' + name][first]
                self.assertEqual(inputs['csi:' + name], CSI + separator + token + ' ' + CSI + separator + 'end')
                self.assertEqual(spans['csi:' + name], [(first + 1, first + 1 + len(token))])   # behind the separator
                after = CSI + separator + MASK + ' ' + CSI
                self.assertEqual(spans['csi:join'], [(first, first + 1), (len(after), len(after) + 1)])
                self.assertEqual(spans[name], [])
                self.assertEqual(common._mask_stages(text, [])[0], CSI + MASK + ' ' + CSI + 'end')

    def test_a_private_key_block_is_masked_in_the_first_round(self):
        """A mask of the first round makes no header of a block, so the second round finds none (`csi:pem` stays empty)."""
        text = CSI + 'x ' + KEY_BLOCK
        spans = spans_of(self.composed(text))
        start = len(CSI) + 2
        self.assertEqual(spans['pem'], [(start, start + len(KEY_BLOCK))])
        self.assertEqual(spans['csi:pem'], [])   # the first round left nothing for the second
        self.assertEqual(spans['csi:separate'], [(len(CSI), len(CSI))])
        self.assertEqual(spans['csi:join'], [(len(CSI), len(CSI) + 1)])

    def test_a_stage_that_did_not_run_has_no_spans(self):
        for text in ('', 'plain words', 'no delimiter, no ' + BEARER.lower(), 'a \x1b without a bracket'):
            with self.subTest(text=text):
                stages = self.composed(text, secrets=())
                for name, before, spans in stages:
                    self.assertEqual((name, before, spans), (name, text, []))
        # the sieve of `authorization` needs a delimiter, the one of `url` needs `://` and `@`
        spans = spans_of(self.composed(AUTH + ' ' + VALUE + ' bob@example.test'))
        self.assertEqual([spans[name] for name in ('url', 'authorization-digest', 'authorization', 'bearer')], [[], [], [], []])

    def test_without_a_free_separator_the_second_round_is_recorded_as_not_run(self):
        used = ''.join(chr(code) for chars in ((0xE000, 0xF900), (0xF0000, 0xFFFFE)) for code in range(*chars))
        text = used + CSI + SHAPES['shape:npm_']
        stages = self.composed(text, secrets=())
        self.assertEqual([spans for _name, _text, spans in stages], [[]] * len(NAMES))

    def test_the_stages_compose_on_documents_and_on_mixed_texts(self):
        secrets = [ENV, VALUE[:12]]
        pieces = [text for text, _matched in stage_cases().values()]
        pieces += [CSI, '\n', ' ', '"', "'", '\\"', ':', '=', CSI + SHAPES['shape:sk-'], 'pa' + 't=', 'https://', '@', MASK]
        rng = random.Random(2120)
        texts = [''.join(rng.choice(pieces) for _ in range(rng.randint(1, 8))) for _ in range(400)]
        texts += [(ROOT / name).read_text(encoding='utf-8')[:20000] for name in ('docs/development.md', 'CHANGELOG.md')]
        replaced = set()
        for text in texts:
            replaced.update(name for name, _text, spans in self.composed(text, secrets) if spans)
        self.assertGreater(len(replaced), 20, sorted(replaced))

    def test_the_stages_compose_on_the_random_cases_of_the_differential_test(self):
        """K2 compares only the path that records nothing; a part of its cases goes here through the recording one."""
        replaced = Counter()
        for name, make, _count, _least in differential.F0_GENERATORS:
            if name == 'html':   # not a string
                continue
            rng = random.Random(f'{differential.K2_SEED}/stages/{name}')
            with differential.clean_environment():
                secrets = common._environment_secrets()
                for _ in range({'long': 20, 'csi': 2000}.get(name, 250)):   # each shape needs a case of the second round
                    replaced.update(stage for stage, _text, spans in self.composed(make(rng), secrets) if spans)
        # the generator has no GitLab token with a body too short for a glued one: only the second round masks it behind a colour sequence
        short = self.composed(CSI + 'glpat' + '-' + ALNUM[:12], secrets=())
        replaced.update(stage for stage, _text, spans in short if spans)
        self.assertEqual({name for name in NAMES if not replaced[name]}, FIRST_ROUND_ONLY, 'stages without a case')


if __name__ == '__main__':
    unittest.main()
