"""The window sieve of the masking (CORE-2120-RMASK): a stage of `common._mask_text` runs only on the lines around its trigger words
(but the private key blocks run over the whole text, and `Authorization: Digest` ends the sieve).

The sieve is an optimisation and never decides what is secret. It must give, byte for byte, the text of the full pipeline; whenever that is not
proven for a text, it gives None and the caller runs the full pipeline:

- `full:letters`: a character outside ASCII that `re` with `(?i)` takes for an ASCII letter (`FOLD_LETTERS`), so `lower()` would miss a word;
- `full:csi`: the start of a terminal control sequence, with or without its `[`: the second round over the token shapes depends on such a mark
  anywhere in the text, and a mask `[REDACTED]` can itself add the `[` behind a bare start;
- `full:catalogue`: a stage without a rule in `RULES`, or with other patterns than the ones its rule was written for (the pin);
- `full:digest`: `Authorization: Digest`, whose list of parameters may run over any number of lines (it gets no windows);
- `full:fuse`: a match that touches the edge of its window (`fused`): it might have been longer, or begin earlier, in the whole text.

A window: the lines (as `str.splitlines()` splits them, the one definition of a line here) that fulfil the line condition of the stage, one line on
each side, windows that touch joined, and extended downwards while one of the last two lines is blank or ends with something behind which the
pattern of the stage lets white space in (`Rule.words`, a quote, `=`, `:`): the last line a match can reach then has a line of margin behind it,
so a value in the next line of its key does not trip the fuse. No pattern of a stage has a match that begins before the line of its trigger word, and
apart from that white space none goes over a line break, except inside a quoted value (over the breaks of `splitlines` other than LF and CR),
which then takes the rest of the window and trips the fuse. The private key blocks have no windows: they run over the whole text.

The module never imports `common` (which imports it): the stages are handed in, as `(name, run, sources)`; `run(text, spans)` is the very function
of the full pipeline and `sources` are the patterns (and literals) it reads, None for a stage that names none.
"""
from __future__ import annotations

from bisect import bisect_right
from functools import lru_cache
import hashlib
from itertools import accumulate
import re
from typing import NamedTuple

from . import secret_words

THRESHOLD = 4096   # the sieve takes only a text longer than this; read at every call (a test sets it to -1)
COUNTS = None      # a `collections.Counter` of the paths taken (a test sets it); the keys name stages and paths, never anything of a text
# every character outside ASCII that `re.fullmatch('[a-z]', char, re.I)` accepts (a test derives the set from the whole of Unicode)
FOLD_LETTERS = '\u0130\u0131\u017f\u212a'
_PUNCTUATION = ('"', "'", '=', ':')


class Rule(NamedTuple):
    """How a stage is sieved. `pin`: `pin_of` of the sources the rule was written for. `literals`: the trigger words, lower case; every match of the
    stage begins on a line that holds one. `line(folded_line)`: the further condition of such a line, None for none. `words`: the words behind which
    the pattern lets a line break in. `gate`: the stage has no windows of its own result; the prefix of its pattern in a window means the full
    pipeline. `whole`: the stage runs over the whole text."""
    pin: str
    literals: tuple = ()
    line: object = None
    words: tuple = ()
    gate: bool = False
    whole: bool = False


def _key_value_line(line):
    """`line` (lower case) holds a key of the long pairs with `=` or `:` somewhere behind it, or ends with one, also in quotes (the delimiter then
    stands in a later line)."""
    hits = [at for at in (line.find(word) for word in ('passw', 'token', 'secret', 'key')) if at >= 0]
    if not hits:
        return False
    if max(line.rfind('='), line.rfind(':')) > min(hits):
        return True
    end = line.rstrip()
    if end.endswith(('"', "'")):
        end = end[:-1]
    return end.endswith(('password', 'passwd', 'token', 'secret', 'key'))


def _short_pair_line(line):
    """`line` (lower case) holds `pat` or `pwd` with `=` or `:` somewhere behind it (the short pairs never go to a next line for the delimiter)."""
    hits = [at for at in (line.find('pat'), line.find('pwd')) if at >= 0]
    return bool(hits) and max(line.rfind('='), line.rfind(':')) > min(hits)


_AUTHORIZATION_WORDS = ('authorization', 'bearer', 'basic', 'digest')
RULES = {
    'url': Rule('cf1fc9b8', ('://',)),
    'shape:ghp_': Rule('9c398f1d', ('ghp_', 'gho_', 'ghu_', 'ghs_', 'ghr_')),
    'shape:github_pat_': Rule('314b5163', ('github_pat_',)),
    'shape:glpat-': Rule('a10579bd', ('glpat-',)),
    'shape:xoxa-': Rule('6de687ca', ('xoxa-', 'xoxb-', 'xoxp-', 'xoxr-', 'xoxs-')),
    'shape:sk-ant-': Rule('3f7c6d64', ('sk-ant-', 'sk-proj-', 'sk-svcacct-')),
    'shape:sk-': Rule('4c1b24f3', ('sk-',)),
    'shape:k_live_': Rule('a71d9785', ('k_live_', 'k_test_')),
    'shape:AKIA': Rule('e246bd60', ('akia', 'asia')),
    'shape:AIza': Rule('ab9803a5', ('aiza',)),
    'shape:npm_': Rule('d588a3d4', ('npm_',)),
    'shape:eyJ': Rule('a1bc7e08', ('eyj',)),
    'shape:hooks.slack.com/services/': Rule('f0fc9562', ('hooks.slack.com/services/',)),
    'pem': Rule('01ec630d', whole=True),
    'authorization-digest': Rule('80c688ab', ('author',), words=_AUTHORIZATION_WORDS, gate=True),
    'authorization': Rule('d9e4a729', ('author',), words=_AUTHORIZATION_WORDS),
    'bearer': Rule('7d999b06', ('bearer',), words=('bearer',)),
    'key-value': Rule('622d64c2', ('passw', 'token', 'secret', 'key'), _key_value_line, ('password', 'passwd', 'token', 'secret', 'key')),
    'short-pairs': Rule('4719bb51', ('pat', 'pwd'), _short_pair_line),
}


@lru_cache(maxsize=64)
def _digest_of(parts):
    return hashlib.sha256(repr(parts).encode('utf-8')).hexdigest()[:8]


def pin_of(sources):
    """A short digest of the patterns (source and flags) and literals a stage reads."""
    return _digest_of(tuple((item.pattern, int(item.flags)) if isinstance(item, re.Pattern) else item for item in sources))


@lru_cache(maxsize=4)
def digest_prefix(source):
    """The first group of the source of `_AUTHORIZATION_DIGEST` as a pattern of its own: everything of a match up to its list of parameters."""
    if not source.startswith('(?i)('):
        raise ValueError('the pattern of the Digest stage does not begin with its flag and a group')
    depth, inside_class, position = 0, False, 4
    while position < len(source):
        char = source[position]
        if char == '\\':
            position += 1
        elif inside_class:
            inside_class = char != ']'
        elif char == '[':
            inside_class = True
        elif char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
            if not depth:
                return re.compile('(?i)' + source[4:position + 1])
        position += 1
    raise ValueError('the first group of the pattern of the Digest stage is not closed')


def count(key):
    if COUNTS is not None:
        COUNTS[key] += 1


def find_lines(text, folded, starts, literals):
    """The numbers (sorted) of the lines of `text` that hold one of `literals` in `folded` (`text.lower()`, of the same length); `starts`: where
    every line begins, and the length of the text behind them. The one search for lines (the native variant replaces it)."""
    found = set()
    for literal in literals:
        at = folded.find(literal)
        while at >= 0:
            number = bisect_right(starts, at) - 1
            found.add(number)
            at = folded.find(literal, starts[number + 1])
    return sorted(found)


def windows(folded, starts, lines, words):
    """`(start, end)` of the windows around `lines` (sorted numbers): one line on each side, extended downwards while one of the last two lines is
    blank or ends with one of `words` or with `_PUNCTUATION`, joined when they touch. Linear: the last line of a window only moves down, and each
    line is looked at no more than twice."""
    def goes_on(number):
        stripped = folded[starts[number]:starts[number + 1]].rstrip()
        return not stripped or stripped.endswith(ends)

    total, ends, next_line = len(starts) - 1, words + _PUNCTUATION, 0
    while next_line < len(lines):
        first, last = max(lines[next_line] - 1, 0), min(lines[next_line] + 1, total - 1)
        next_line += 1
        while True:
            if next_line < len(lines) and lines[next_line] - 1 <= last + 1:
                last = max(last, min(lines[next_line] + 1, total - 1))
                next_line += 1
                continue
            if last < total - 1 and (goes_on(last) or goes_on(last - 1)):
                last += 1
                continue
            break
        yield starts[first], starts[last + 1]


def fused(spans, window, start, total):
    """True when a match of `spans` (in the coordinates of `window`, which begins at `start` of a text of `total` characters) touches an edge of the
    window behind which the text goes on: it begins at the first character, or nothing but white space follows it."""
    goes_before, goes_after, trimmed = start > 0, start + len(window) < total, len(window.rstrip())
    return any((goes_before and begin == 0) or (goes_after and end >= trimmed) for begin, end in spans)


def _sieve(text, stages):
    """`(path, masked_text_or_None, names_of_the_stages_that_masked_in_less_than_the_whole_text)`."""
    if not text.isascii() and any(letter in text for letter in FOLD_LETTERS):
        return 'full:letters', None, ()
    if any(mark[:-1] in text for mark in secret_words._CSI_MARKS):
        return 'full:csi', None, ()
    for name, _run, sources in stages:
        rule = RULES.get(name)
        if rule is None or sources is None or pin_of(sources) != rule.pin:
            return 'full:catalogue', None, ()
    count(('finder', 'python'))
    folded = starts = None
    narrowed = []
    for name, run, sources in stages:
        rule = RULES[name]
        if rule.whole:
            masked = run(text, None)
            if masked is not text:
                text, folded, starts = masked, None, None
            continue
        if folded is None:
            folded = text.lower()
            if len(folded) != len(text):
                raise ValueError('lower() changed the length of the text')
        if not any(literal in folded for literal in rule.literals):
            continue
        if starts is None:
            starts = list(accumulate(map(len, text.splitlines(keepends=True)), initial=0))
        lines = find_lines(text, folded, starts, rule.literals)
        if rule.line is not None:
            lines = [number for number in lines if rule.line(folded[starts[number]:starts[number + 1]])]
        if rule.gate:
            prefix = digest_prefix(sources[0].pattern)
            if any(prefix.search(text[start:end]) for start, end in windows(folded, starts, lines, rule.words)):
                return 'full:digest', None, ()
            continue
        pieces, done, covered = [], 0, 0
        for start, end in windows(folded, starts, lines, rule.words):
            window, spans = text[start:end], []
            masked = run(window, spans)
            covered += end - start
            if spans:
                if fused(spans, window, start, len(text)):
                    return 'full:fuse', None, ()
                pieces += [text[done:start], masked]
                done = end
        if pieces:
            if covered < len(text):
                narrowed.append(name)
            pieces.append(text[done:])
            text, folded, starts = ''.join(pieces), None, None
    return 'sieve', text, narrowed


def sieved(text, stages):
    """The stages behind the secrets over `text` (the secrets already masked), each on its windows, or None: run the full pipeline. `stages()` gives
    the stages in the order of the pipeline. An error of any kind is never passed on and never leaves a text partly masked: it is counted and the
    answer is None."""
    try:
        path, masked, narrowed = _sieve(text, stages())
    except Exception as error:
        count(('error', type(error).__name__))
        return None
    count(('path', path))
    for name in narrowed:
        count(('stage', name))
    return masked
