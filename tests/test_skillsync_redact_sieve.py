"""CORE-2120-RMASK, F3: the window sieve of the masking (`mask_sieve`) gives the text of the full pipeline (`common._mask_stages`), byte for byte.

K9 a-e, g and i, the conditions of K3 (every one has a mutant that turns a test here red), the safety net, linearity and the errors of the sieve.

Every secret is composed at run time from fragments: no literal that looks like a secret stands in this file (gitleaks). Every test runs in a clean
environment, and no assertion prints a text or a list of secrets: a failure names the case only.
"""
import os
import random
import re
import sys
import tempfile
import time
import types
import unittest
from collections import Counter
from itertools import accumulate
from unittest import mock

import test_skillsync_redact_linear as linear

from skillsync_workflow import common, linesieve, mask_sieve, secret_words

ALNUM = 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0'
VALUE = 'Hq7' + 'Lm2Zp9' + 'Xw4Rt8Kd'
AUTH = 'Author' + 'ization'
BEARER = 'Bea' + 'rer'
PASSWORD = 'pass' + 'word'
TOKEN = 'to' + 'ken'
MASK = '[REDACTED]'
BREAKS = ('\n', '\r\n', '\r', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\x85', '\u2028', '\u2029')
FILLER = 'plain prose of a long document, nothing to hide here'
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
KEY_BEGIN = '-----BEGIN ' + 'PRIVATE KEY-----'
KEY_END = '-----END ' + 'PRIVATE KEY-----'
SAMPLES = {
    'url': 'https://bob:' + VALUE + '@host.example.test/x',
    **SHAPES,
    'authorization': AUTH + ': Basic ' + VALUE,
    'authorization-quoted': '"' + AUTH + '": "' + BEARER + ' ' + VALUE + '"',
    'authorization-serialized': '{\\"' + AUTH + '\\": \\"Basic ' + VALUE + '\\"}',
    'authorization-digest': AUTH + ': Digest username="x", response="' + VALUE + '"',
    'bearer': BEARER + ' ' + VALUE,
    'key-value': PASSWORD + ' = ' + VALUE,
    'key-value-quoted': '"api' + '_key" : "' + VALUE + ' ' + VALUE + '"',
    'short-pairs': 'pw' + 'd="' + VALUE + '"',
    'short-pairs-compound': 'GITHUB_PA' + 'T_RO: ' + VALUE,
}


def lines(count, fill=FILLER):
    return ''.join(f'{fill}\n' for _ in range(count))


def around(part):
    """`part` far from both ends of a text, on lines of its own."""
    return lines(5) + part + '\n' + lines(5)


def full(text, secrets=()):
    return common._mask_stages(text, list(secrets))[0]


class Sieve(unittest.TestCase):
    """A clean environment, no machine config, the threshold of the sieve at -1 and a fresh counter for every call of `run_sieve`."""

    def setUp(self):
        absent = os.path.join(tempfile.gettempdir(), 'skillsync-f3-absent-config', 'config.yaml')
        for patch in (mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': absent}, clear=True),
                      mock.patch.object(common, '_windows_environment', lambda: []),
                      mock.patch.object(mask_sieve, 'THRESHOLD', -1)):
            patch.start()
            self.addCleanup(patch.stop)
        mask_sieve.reset()   # the environment is another one: the native sieve of the process is made again
        self.addCleanup(mask_sieve.reset)

    def run_sieve(self, text, secrets=()):
        with mock.patch.object(mask_sieve, 'COUNTS', Counter()) as counts:
            masked = common._mask_text(text, list(secrets))
        return masked, counts

    def check(self, text, path=None, secrets=(), case=''):
        """The sieve gives the text of the full pipeline, without an error and (with `path`) by that path. Returns the counter."""
        masked, counts = self.run_sieve(text, secrets)
        self.assertTrue(masked == full(text, secrets), f'the sieve differs from the full pipeline: {case}')
        self.assertEqual([key for key in counts if key[0] == 'error'], [], case)
        if path is not None:
            self.assertEqual([key[1] for key in counts if key[0] == 'path'], [path], case)
        return counts

    def hidden(self, text, path=None, case='', part=VALUE):
        self.check(text, path, case=case)
        self.assertFalse(part in self.run_sieve(text)[0], f'not masked: {case}')


class ThresholdAndCounters(Sieve):
    def test_only_a_text_longer_than_the_threshold_goes_to_the_sieve(self):
        with mock.patch.object(mask_sieve, 'THRESHOLD', 4096):
            for length, path in ((4096, 'short'), (4097, 'sieve')):
                text = (SAMPLES['bearer'] + '\n' + lines(100))[:length]
                self.assertEqual(len(text), length)
                self.check(text, path)

    def test_the_default_threshold(self):
        self.assertEqual(mask_sieve.__dict__['THRESHOLD'], -1)   # patched by setUp; the source states the value of the contract
        with open(mask_sieve.__file__, encoding='utf-8') as source:
            self.assertRegex(source.read(), r'(?m)^THRESHOLD = 4096 ')

    def test_nothing_is_counted_without_a_counter(self):
        with mock.patch.object(mask_sieve, 'COUNTS', None):
            self.assertTrue(common._mask_text(around(SAMPLES['bearer']), []) == full(around(SAMPLES['bearer'])))

    def test_every_stage_masks_in_windows_and_says_so(self):
        for name, sample in SAMPLES.items():
            with self.subTest(case=name):
                if name == 'authorization-digest':
                    self.hidden(around(sample), 'full:digest', name)
                    continue
                with linear.the_variant():
                    self.hidden(around(sample), 'sieve', name, part=sample if name.startswith('shape:') else VALUE)
                    counts = self.run_sieve(around(sample))[1]
                # one search for every version of the text: as given, and behind every stage that changed it, while a stage is left to read it
                trace = common._mask_stages(around(sample), [])[1]
                changes = sum(bool(spans) for stage, _input, spans in trace if stage not in ('secrets', 'short-pairs'))
                self.assertEqual({key[1]: number for key, number in counts.items() if key[0] == 'finder'}, {linear.FINDER: 1 + changes})
                stages = [key[1] for key in counts if key[0] == 'stage']
                self.assertTrue(stages, name)
                if name in mask_sieve.RULES:
                    self.assertIn(name, stages)

    def test_a_window_that_is_the_whole_text_is_not_counted_as_a_stage(self):
        counts = self.check(SAMPLES['bearer'], 'sieve')
        self.assertEqual([key for key in counts if key[0] == 'stage'], [])


class ReasonsForTheFullPass(Sieve):
    def test_the_letters_outside_ascii_that_read_as_ascii(self):   # K9 a
        letter = re.compile('[a-z]', re.I)
        found = {chr(code) for code in range(128, sys.maxunicode + 1) if letter.fullmatch(chr(code))}
        self.assertEqual(found, set(mask_sieve.FOLD_LETTERS))

    def test_lower_keeps_the_length_of_every_other_character(self):   # K9 b
        longer = [code for code in range(sys.maxunicode + 1) if len(chr(code).lower()) != 1 and chr(code) not in mask_sieve.FOLD_LETTERS]
        self.assertEqual(longer, [])

    def test_each_of_these_letters_turns_the_sieve_off(self):
        cases = {'\u0130': 'AUTHOR\u0130ZATION: ' + VALUE, '\u0131': 'author\u0131zation: ' + VALUE,
                 '\u017f': 'pa\u017f\u017fword=' + VALUE, '\u212a': 'to\u212aen=' + VALUE}
        for letter, sample in cases.items():
            with self.subTest(letter=ascii(letter)):
                self.hidden(around(sample), 'full:letters', ascii(letter))

    def test_a_letter_in_a_secret_does_not_count(self):
        secret = 'environment\u017fzq5523value'
        self.check(around('see ' + secret), 'sieve', secrets=[secret])

    def test_every_start_of_a_colour_sequence_with_and_without_its_bracket(self):
        self.assertEqual(len(secret_words._CSI_MARKS), 7)
        token, key_id = SHAPES['shape:ghp_'], SHAPES['shape:AKIA']
        for mark in secret_words._CSI_MARKS:
            for start in (mark, mark[:-1]):
                for what, glued in (('token', token), ('access key', key_id)):
                    with self.subTest(start=ascii(start), before=what):
                        # the first round masks what stands behind the start, and the mask adds the `[`: the second round then finds the glued token
                        text = around('log ' + start + glued) + 'id ' + key_id + token + '\n' + lines(5)
                        self.hidden(text, 'full:csi', ascii(start), part=token)

    def test_the_digest_list_over_any_number_of_lines(self):
        head, tried = AUTH, Counter()
        for gap in ('', ' ', *BREAKS, '\n\n', ' \t\n\n  ', '\n\x0c\n', '\u2028\u2028'):
            for quote in ('', '"', "'", '\\"', '\\\\"'):
                for place in range(4):
                    gaps = [gap if at == place else '' if at == 2 else ' ' for at in range(4)]   # no space behind an opening quote
                    text = around(f'{head}{quote}{gaps[0]}:{gaps[1]}{quote}{gaps[2]}Digest{gaps[3] or " "}username="x",\n response="{VALUE}"')
                    if not common._AUTHORIZATION_DIGEST.search(text):
                        continue
                    case = f'gap {ascii(gap)} at {place}, quote {ascii(quote)}'
                    self.hidden(text, 'full:digest', case)
                    tried[quote] += 1
        self.assertGreater(min(tried[quote] for quote in ('', '"', "'", '\\"', '\\\\"')), 20)

    def test_digest_without_authorization_keeps_the_sieve(self):
        self.check(around('a message ' + 'digest username="x" of ' + AUTH + ' rules'), 'sieve')

    def test_the_prefix_of_the_digest_pattern_is_its_first_group(self):
        prefix = mask_sieve.digest_prefix(common._AUTHORIZATION_DIGEST.pattern)
        self.assertEqual(prefix.groups, 1)
        self.assertEqual(prefix.flags, common._AUTHORIZATION_DIGEST.flags)
        self.assertTrue(common._AUTHORIZATION_DIGEST.pattern.startswith(prefix.pattern))
        for gap in (' ', '\n', '\r\n\r\n'):
            text = f'{AUTH}{gap}={gap}"Digest{gap}a="{VALUE}", b=c'
            self.assertEqual(prefix.match(text).span(), common._AUTHORIZATION_DIGEST.match(text).span(1))
        for wrong in ('digest', '(?i)digest', '(?i)(digest'):
            with self.assertRaises(ValueError):
                mask_sieve.digest_prefix(wrong)


class Catalogue(Sieve):   # K9 c, d, e, g, i
    def names(self):
        return [name for name, _run, _sources in common._sieve_stages()]

    def test_the_stages_of_the_sieve_are_the_stages_of_the_pipeline(self):
        trace = common._mask_stages(around('x'), [])[1]
        ran = [name for name, _input, _spans in trace if name != 'secrets' and not name.startswith('csi:')]
        self.assertEqual(self.names(), ran)
        self.assertEqual(sorted(mask_sieve.RULES), sorted(ran))
        for name, _run, sources in common._sieve_stages():
            self.assertEqual(mask_sieve.RULES[name].pin, mask_sieve.pin_of(sources),
                             f'the patterns of {name} changed: check its rule in mask_sieve.RULES, then set the pin to {mask_sieve.pin_of(sources)}')

    def test_a_new_stage_turns_the_sieve_off(self):
        added = ('new', lambda text, folded, delimited: True, lambda text, spans: text.replace('new' + 'secret', MASK))
        text = around('a new' + 'secret here')
        for name in ('_STAGES_BEFORE_SHAPES', '_STAGES_AFTER_SHAPES'):
            with self.subTest(catalogue=name), mock.patch.object(common, name, (*getattr(common, name), added)):
                self.hidden(text, 'full:catalogue', name, part='new' + 'secret')
                with mock.patch.dict(common._STAGE_PATTERNS, {'new': lambda: (re.compile('new' + 'secret'),)}):
                    self.hidden(text, 'full:catalogue', 'patterns but no rule', part='new' + 'secret')

    def test_a_new_token_shape_turns_the_sieve_off(self):
        shape = (('zz_',), re.compile(r'zz_[a-z]{8}\s+[a-z]{8}'))   # over lines: windows of one line beside the trigger would not hold it
        with mock.patch.object(secret_words, 'TOKEN_SHAPES', (*secret_words.TOKEN_SHAPES, shape)):
            self.hidden(around('zz_abcdefgh\n\n\nijklmnop'), 'full:catalogue', part='ijklmnop')

    def test_a_changed_pattern_turns_the_sieve_off(self):
        for owner, attribute in ((common, '_URL_CREDENTIALS'), (common, '_AUTHORIZATION'), (common, '_AUTHORIZATION_DIGEST'), (common, '_BEARER'),
                                 (common, '_SECRET_KEY_VALUE'), (secret_words, '_SHORT_KEY'), (secret_words, '_VALUE'), (secret_words, '_PRIVATE_KEY')):
            old = getattr(owner, attribute)
            with self.subTest(pattern=attribute), mock.patch.object(owner, attribute, re.compile(old.pattern + '(?:)', old.flags)):
                self.check(around(SAMPLES['bearer']), 'full:catalogue', case=attribute)
        shapes = secret_words.TOKEN_SHAPES
        for position, (literals, pattern) in enumerate(shapes):
            changed = (*shapes[:position], (literals, re.compile(pattern.pattern + '(?:)', pattern.flags)), *shapes[position + 1:])
            with self.subTest(shape=literals[0]), mock.patch.object(secret_words, 'TOKEN_SHAPES', changed):
                self.check(around(SAMPLES['bearer']), 'full:catalogue', case=literals[0])

    def test_the_triggers_are_the_literals_of_the_patterns(self):   # K9 c
        rules = mask_sieve.RULES
        for literals, _pattern in secret_words.TOKEN_SHAPES:
            self.assertEqual(rules['shape:' + literals[0]].literals, tuple(literal.lower() for literal in literals))
        self.assertIn('://', common._URL_CREDENTIALS.pattern)
        self.assertEqual(rules['url'].literals, ('://',))
        for stage, pattern in (('authorization', common._AUTHORIZATION), ('authorization-digest', common._AUTHORIZATION_DIGEST), ('bearer', common._BEARER)):
            for literal in rules[stage].literals:
                self.assertIn(literal, pattern.pattern)
        for key in self.keys():
            self.assertTrue(any(word in key for word in rules['key-value'].literals), key)
        short = re.match(r'\(\?m\)\[Pp\]\(\?:\[Aa\]\[Tt\]\|\[Ww\]\[Dd\]\)', secret_words._SHORT_KEY.pattern)
        self.assertIsNotNone(short, 'the beginning of the short key pattern changed')
        self.assertEqual(rules['short-pairs'].literals, ('pat', 'pwd'))

    def keys(self):
        """Every key `_SECRET_KEY_VALUE` takes, from its source."""
        source = re.match(r'\(\?im\)\(\(\?:([^()]*)\)', common._SECRET_KEY_VALUE.pattern).group(1)
        keys = []
        for alternative in source.split('|'):
            keys += [alternative.replace('[-_]?', sign) for sign in ('', '-', '_')] if '[-_]?' in alternative else [alternative]
        self.assertGreaterEqual(len(keys), 16)
        return keys

    def test_every_key_passes_its_line_condition(self):
        condition = mask_sieve.RULES['key-value'].line
        for key in self.keys():
            for quote in ('', '"', "'"):
                for line in (f'{key}{quote}=v\n', f'{key}{quote} : v\n', f'x {quote}{key}{quote}\n', f'{key}{quote}  \r\n', f'# monkey patch {key}\n'):
                    self.assertTrue(condition(line), ascii(line))
        self.assertFalse(condition('the keys of a piano\n'))
        short = mask_sieve.RULES['short-pairs'].line
        for line in ('pat=v', 'pwd: v', '"pat": v', 'github_pat_ro: v', 'db_pwd_prod = v', '--pwd=v'):
            self.assertTrue(short(line), line)
        self.assertFalse(short('a path or a pattern\n'))

    def test_the_line_conditions_in_a_long_text(self):
        for name, text in (('key at the end of a line', f'{PASSWORD}\n= {VALUE}'), ('quoted key', f'"{PASSWORD}"\n: {VALUE}'),
                           ('key behind monkey', '# monkey patch api' + f'_key\n= "{VALUE}"'), ('pat with a colon', 'pa' + f't": {VALUE}'),
                           ('compound pat', 'GITHUB_PA' + f'T_RO: {VALUE}'), ('camel case', f'githubPat: {VALUE}'), ('pwd', f'DB_PWD = {VALUE}')):
            with self.subTest(case=name):
                self.hidden(around(text + ' and more'), 'sieve', name)

    def test_the_literals_of_every_rule_are_literals_of_the_native_sieve(self):   # K9, step R
        searched = {name: rule.literals for name, rule in mask_sieve.RULES.items() if not rule.whole}
        self.assertEqual(sorted(searched), sorted(name for name in self.names() if name != 'pem'))
        for name, literals in searched.items():
            with self.subTest(stage=name):
                self.assertEqual(linesieve.check_literals(literals), literals)
        with self.assertRaises(ValueError):   # the control: the check is not one that takes anything
            linesieve.check_literals(('Bea' + 'rer',))

    def test_the_words_of_the_extension_are_the_words_of_the_patterns(self):   # K9 d
        rules = mask_sieve.RULES
        schemes = re.search(r'\(\?:\(\?:([a-z|]+)\)\\s\+\)\?', common._AUTHORIZATION.pattern).group(1).split('|')
        self.assertEqual(set(rules['authorization'].words), {'authorization', *schemes})
        self.assertEqual(set(rules['authorization-digest'].words), set(rules['authorization'].words))
        self.assertIn('digest\\s+', common._AUTHORIZATION_DIGEST.pattern)
        self.assertEqual(rules['bearer'].words, (re.search(r'\\b([a-z]+)\\s\+', common._BEARER.pattern).group(1),))
        for key in self.keys():
            self.assertTrue(key.endswith(rules['key-value'].words), key)
        for name in ('url', 'short-pairs', *(name for name in self.names() if name.startswith('shape:'))):
            self.assertEqual(rules[name].words, (), name)

    def test_a_line_break_anywhere_in_a_match(self):
        """Every sample with one or two line breaks at every place: a match that goes over lines must be whole in a window."""
        over_lines = 0
        for name, sample in SAMPLES.items():
            for at in range(len(sample) + 1):
                for gap in (*BREAKS, '\n\n', ' \n \t\n'):
                    text = around(sample[:at] + gap + sample[at:])
                    masked = self.run_sieve(text)[0]
                    self.assertTrue(masked == full(text), f'{name}: {ascii(gap)} at {at}')
                    over_lines += 0 < at < len(sample) and masked.count(MASK) > 0
        self.assertGreater(over_lines, 1000)

    def test_the_value_behind_line_breaks_stays_in_the_sieve(self):
        """The extension rule: these need it, and the safety net is not what saves them (the path says so). Behind the line of the value
        stands a line of margin, so also a value that ends its line stays in the sieve."""
        heads = (AUTH + ':', AUTH + ': Basic', AUTH + ': ' + BEARER, AUTH + ':\nBasic', AUTH + '\n\n:', AUTH + '"\n=\n', AUTH + ':\n' + BEARER,
                 BEARER, PASSWORD + ' =', PASSWORD + '\n\n=', f'"{TOKEN}"\n\n:', 'sec' + 'ret:', 'api' + '_key\n\n\n=')
        for head in heads:
            for end in ('\n', '\n\n\n', '\r\n\r\n'):
                with self.subTest(head=head, end=ascii(end)):
                    self.hidden(around(head + end + VALUE), 'sieve', f'{ascii(head)} {ascii(end)}')

    def test_no_stage_before_the_second_round_takes_characters_away(self):   # K9 e
        text = around('\n'.join(SAMPLES.values()) + f'\n{KEY_BEGIN}\n{VALUE}\n{KEY_END}')
        secret = 'environment' + 'zq5523value'
        trace = common._mask_stages(secret + '\n' + text, [secret])[1]
        first = [stage for stage in trace[:[name for name, _input, _spans in trace].index('csi:separate')]]
        self.assertEqual([name for name, _input, _spans in first], ['secrets', 'url', *SHAPES, 'pem'])
        after = [text_in for _name, text_in, _spans in trace[1:len(first) + 1]]
        # what a match of the stage is: the part that stays, the secret in place of which the mask stands, the part that stays behind it
        hidden = {'secrets': ('', secret, ''), 'url': ('https://', 'bob:' + VALUE, '@'), 'pem': ('', f'{KEY_BEGIN}\n{VALUE}\n{KEY_END}', ''),
                  **{name: ('', token, '') for name, token in SHAPES.items()}}
        for (name, before, spans), behind in zip(first, after):
            head, part, tail = hidden[name]
            self.assertEqual(len(spans), 1, name)
            start, end = spans[0]
            self.assertTrue(before[start:end] == head + part + tail, name)
            self.assertTrue(behind == before[:start] + head + MASK + tail + before[end:], f'{name} changes more than the secret')

    def test_the_pin_of_the_short_pairs_holds_every_pattern_they_read(self):
        names, functions = set(), [secret_words.short_pairs]
        for function in functions:
            for name in function.__code__.co_names:
                value = getattr(secret_words, name, None)
                if isinstance(value, re.Pattern):
                    names.add(name)
                elif isinstance(value, types.FunctionType) and value.__module__ == secret_words.__name__ and value not in functions:
                    functions.append(value)
        self.assertIn('_NEXT_KEY', names)
        self.assertEqual({getattr(secret_words, name) for name in names}, set(secret_words.short_pair_patterns()))
        text = around(SAMPLES['short-pairs'] + ' and more')
        self.hidden(text, 'sieve')
        for name in sorted(names):
            pattern = getattr(secret_words, name)
            with self.subTest(pattern=name), mock.patch.object(secret_words, name, re.compile(pattern.pattern + '(?:)', pattern.flags)):
                self.check(text, 'full:catalogue', case=name)

    def test_every_windowed_stage_has_a_hostile_input(self):   # K9 g
        windowed = [name for name in self.names() if not (mask_sieve.RULES[name].whole or mask_sieve.RULES[name].gate)]
        self.assertEqual([name for name in windowed if name not in linear.HOSTILE_BY_STAGE], [])
        for name in windowed:
            unit, rule = linear.HOSTILE_BY_STAGE[name].lower(), mask_sieve.RULES[name]
            hit = [line for line in unit.splitlines(keepends=True) if any(word in line for word in rule.literals)]
            self.assertTrue(any(rule.line is None or rule.line(line) for line in hit), f'the hostile input of {name} opens no window')


class LinesAndWindows(Sieve):
    def test_a_line_is_a_line_of_splitlines(self):
        for end in BREAKS:
            text = end.join([FILLER] * 5 + [SAMPLES['bearer']] + [FILLER] * 5)
            with self.subTest(end=ascii(end)):
                self.assertIn(('stage', 'bearer'), self.check(text, 'sieve'))

    def test_the_pairs_read_the_same_lines(self):
        for name in ('key-value', 'short-pairs'):
            for end in BREAKS:
                text = end.join([FILLER] * 5 + [SAMPLES[name] + ' and more'] + [FILLER] * 5)
                with self.subTest(case=name, end=ascii(end)):
                    self.assertIn(('stage', name), self.check(text, 'sieve'))

    def test_a_quoted_value_over_the_other_line_breaks(self):
        for inner in ('\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\x85', '\u2028', '\u2029'):
            for head in ('pa' + 't=', 'DB_PWD: ', TOKEN + ': ', PASSWORD + '='):
                value = head + '"a' + inner + 'b' + inner + inner + VALUE + '"'
                for text in (around(value), value + '\n' + lines(5), lines(5) + value):
                    with self.subTest(head=head, inner=ascii(inner)):
                        self.hidden(text, case=f'{head} {ascii(inner)}')

    def test_the_stages_read_the_text_the_earlier_ones_left(self):
        block = KEY_BEGIN + '\n' + lines(40, ALNUM) + KEY_END
        text = around(block) + lines(3) + SAMPLES['key-value'] + '\n' + lines(3) + SAMPLES['bearer'] + '\n' + lines(20)
        self.hidden(text, 'sieve', 'behind a long private key block')
        many = around('\n'.join([SAMPLES['url'], SAMPLES['shape:ghp_'], SAMPLES['authorization'], SAMPLES['key-value'], SAMPLES['short-pairs']]))
        self.hidden(many, 'sieve', 'one stage after another')

    def test_a_private_key_behind_a_token_that_takes_its_end_line(self):
        for name in ('shape:ghp_', 'shape:glpat-', 'shape:eyJ'):
            tail = 'x = a[0]\n' + lines(5) + 'later ' + VALUE + '\nlast]\n' + lines(5)
            with self.subTest(case=name):
                self.hidden(around(KEY_BEGIN + '\nabc\n' + SHAPES[name] + KEY_END) + tail, 'sieve', name)

    def test_secrets_equal_to_parts_of_the_mask(self):
        self.check(around(SAMPLES['authorization'] + '\nsee ' + MASK + ' ' + PASSWORD + '=x'), secrets=[MASK, PASSWORD])
        # the safety net: the full pass starts behind the secrets and does not replace them a second time
        counts = self.check(around(AUTH + ':\n' + BEARER + '"a\x0c' + PASSWORD + '="b\x0c' + VALUE), secrets=['REDACTED', 'ACT'])
        self.assertEqual([key[1] for key in counts if key[0] == 'path'], ['full:fuse'])

    def test_a_match_at_the_edge_of_a_window_sends_the_text_to_the_full_pass(self):
        self.hidden(around('pa' + 't="a\x0cb\x0c' + VALUE + '"'), 'full:fuse')

    def test_the_safety_net_holds_when_a_word_of_the_extension_is_missing(self):
        rules = mask_sieve.RULES
        with mock.patch.dict(rules, {'authorization': rules['authorization']._replace(words=())}):
            for scheme in ('Basic', BEARER):
                for end in ('\n', '\r\n'):
                    with self.subTest(scheme=scheme, end=ascii(end)):
                        self.hidden(around(AUTH + ': ' + scheme + end + VALUE), 'full:fuse', scheme)


class SafetyNet(unittest.TestCase):
    """`fused` on windows made by hand: the two conditions are independent."""

    def test_the_edges(self):
        window = 'abc def\n'
        cases = (('begins at the start of a window inside the text', [(0, 3)], 5, 100, True),
                 ('begins at the start of the text', [(0, 3)], 0, 100, False),
                 ('ends before white space only', [(4, 7)], 5, 100, True),
                 ('ends before white space only, in a window at the start of the text', [(4, 7)], 0, 100, True),
                 ('takes the line end too', [(4, 8)], 5, 100, True),
                 ('ends the text', [(4, 7)], 92, 100, False),
                 ('in the middle', [(1, 6)], 5, 100, False),
                 ('the last of two', [(1, 2), (4, 7)], 5, 100, True),
                 ('no match', [], 5, 100, False))
        for name, spans, start, total, expected in cases:
            with self.subTest(case=name):
                self.assertIs(mask_sieve.fused(spans, window, start, total), expected)


class Windows(unittest.TestCase):
    def test_the_windows_are_apart_and_hold_every_line_with_its_neighbours(self):
        rng = random.Random(2120)
        for case in range(2000):
            text = [rng.choice(['x\n', 'y:\n', '\n', 'bea' + 'rer\n', 'z\n']) for _ in range(rng.randrange(1, 14))]
            starts = list(accumulate(map(len, text), initial=0))
            lines = sorted(rng.sample(range(len(text)), rng.randrange(1, len(text) + 1)))
            spans = list(mask_sieve.windows(''.join(text), starts, lines, ('bearer',)))
            self.assertTrue(all(left[1] < right[0] for left, right in zip(spans, spans[1:])), f'case {case}: windows touch or overlap')
            for number in lines:
                low, high = starts[max(number - 1, 0)], starts[min(number + 2, len(text))]
                self.assertTrue(any(start <= low and high <= end for start, end in spans), f'case {case}: line {number}')
            for _start, end in spans:
                last = starts.index(end) - 1
                plain = all(line.strip() and not line.rstrip().endswith((':', 'bearer')) for line in text[max(last - 1, 0):last + 1])
                self.assertTrue(end == starts[-1] or plain, f'case {case}: a match may reach the last line of a window')


class Errors(Sieve):
    TEXT = around('\n'.join([SAMPLES['url'], SAMPLES['bearer'], SAMPLES['key-value']]))

    def setUp(self):
        super().setUp()
        os.environ[linesieve.ENV] = '0'   # these break the search of the Python finder; the native one: test_skillsync_redact_native

    def assert_full_and_counted(self, patch, name):
        expected = full(self.TEXT)
        with patch:
            masked, counts = self.run_sieve(self.TEXT)
        self.assertTrue(masked == expected, 'after an error of the sieve the text is not the text of the full pipeline')
        self.assertEqual(counts['error', name], 1)
        self.assertEqual([key for key in counts if key[0] in ('path', 'stage')], [])

    def test_an_error_of_the_search_for_lines(self):
        self.assert_full_and_counted(mock.patch.object(mask_sieve, 'find_lines', side_effect=RuntimeError('x')), 'RuntimeError')

    def test_an_error_after_a_stage_has_masked(self):
        real = mask_sieve.find_lines

        def second_time_broken(*args, seen=[]):
            seen.append(1)
            if len(seen) > 1:
                raise KeyError('x')
            return real(*args)
        self.assert_full_and_counted(mock.patch.object(mask_sieve, 'find_lines', second_time_broken), 'KeyError')

    def test_an_error_of_the_catalogue(self):
        self.assert_full_and_counted(mock.patch.object(common, '_sieve_stages', side_effect=MemoryError()), 'MemoryError')

    def test_an_interrupt_goes_on(self):
        with mock.patch.object(mask_sieve, 'find_lines', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            common._mask_text(self.TEXT, [])


class Linear(Sieve):
    """The cost of the sieve grows with the length of the text, also for inputs where every line opens a window or extends one."""

    UNITS = {
        'every fourth line a key': 'key:\na:\na:\na:\n',
        'lines that end with bearer and the key word': 'a ' + 'bea' + 'rer\nb ' + 'pass' + 'word\n',
        'blank lines behind a trigger': 'author\n\n\n\n\n\n\n\n',
        'one long line with words and no delimiter': 'key token ',
        'every line a trigger of its own window': 'pat=\n\n\n\n',
    }

    def test_hostile_inputs(self):
        for name, unit in self.UNITS.items():
            times = []
            for size in (200_000, 800_000):   # long enough for the time to stand above the noise
                text = linear.repeated(unit, size)
                best = min(self.timed(text) for _ in range(3))
                times.append(best)
            with self.subTest(case=name):
                self.assertLess(times[1], 5.0)
                self.assertLess(times[1], 9 * times[0] + 0.02, 'four times the text, far more than four times the time')

    def timed(self, text):
        with mock.patch.object(mask_sieve, 'COUNTS', Counter()) as counts:
            started = time.perf_counter()
            common._mask_text(text, [])
            spent = time.perf_counter() - started
        self.assertEqual([key for key in counts if key[0] == 'error'], [])
        self.assertTrue(counts['path', 'sieve'] or counts['path', 'full:fuse'])
        return spent


if __name__ == '__main__':
    unittest.main()
