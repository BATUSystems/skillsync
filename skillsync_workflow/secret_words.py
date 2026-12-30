"""THE definition of what makes a name or a piece of text a secret, for every mask and secret scan of the generator (`common.redact`, report keys,
the flags of a recorded command, the secret scans of `feedback` and `prototype`, the URL parameters in the messages of `layers`).

A leaf module (it imports nothing of the package), so that `layers` and `common` can both use it. Everything here is a HEURISTIC.
"""
from __future__ import annotations

import re

# Words that make a name secret. `pat` and `pwd` count only as a whole part of a name (`GITHUB_PAT`, `db-pwd`, `githubPat`), not as a piece of
# `PATH`, `compat`, `xPath` or `--pattern`; `PWD` itself is the working directory.
SECRET_WORDS = r'token|secret|password|passwd|credential'
SHORT_SECRET_WORDS = r'(?:pat|pwd)'
KEY_WORDS = r'api[-_]?key|access[-_]?key|private[-_]?key|secret[-_]?key'   # names of keys that are secrets although none of the words is in them
ENVIRONMENT_NAME = re.compile(rf'(?i){SECRET_WORDS}|api_?key|(?:^|_){SHORT_SECRET_WORDS}(?:_|$)')
_REPORT_NAME = re.compile(rf'(?i){SECRET_WORDS}|api[_-]?key|authorization|(?:^|[_. -]){SHORT_SECRET_WORDS}(?:$|[_. -])')
# a piece of the name of a command line flag; wider on purpose (`--pass`, `--auth`, `--key`): the value is only the word after the flag
FLAG_WORD = rf'(?:{SECRET_WORDS}|key|pass|auth|(?<=[_.-]){SHORT_SECRET_WORDS}(?![A-Za-z0-9])|(?-i:(?:(?<=[a-z0-9])(?:Pat|PAT|Pwd|PWD)|(?<=[A-Z])(?:Pat|Pwd))(?![a-z])))'
_QUERY_ONLY = frozenset({'pass', 'pwd', 'auth', 'key', 'sig', 'signature'})   # parameters of a URL that carry a secret under a name too common elsewhere
_CAMEL_PART = re.compile(r'(?:(?<=[a-z0-9])(?=(?:Pat|PAT|Pwd|PWD)(?![a-z]))|(?<=[A-Z])(?=(?:Pat|Pwd)(?![a-z])))')
WORKDIR_NAMES = frozenset({'PWD', 'OLDPWD', 'OLD_PWD', 'INIT_PWD'})   # variables of shells and of npm that hold a working directory
_PATH_VALUE = re.compile(r'[\x22\x27]?(?:[/~\\]|[A-Za-z]:[\\/]|\$(?:[({]|PWD\b)|\.{1,2}(?:[\s/\\\x22\x27]|$))')
_CODE_START = re.compile(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*([(\[])')   # a call or an item of a name
_SPACED_EQUALS = re.compile(r'[ \t]=[ \t]+$')
_WORD = re.compile(r'[^\s,;]*')
_NEXT_KEY = re.compile(r'([A-Za-z_][\w-]*):(?=\s|$)')


def name_parts(name):
    """`name` with the camelCase parts `Pat` and `Pwd` set apart (`githubPat` -> `github_Pat`), so that they count as parts of the name."""
    return _CAMEL_PART.sub('_', str(name))


def environment_name(name):
    """True when the environment variable `name` says that it holds a secret."""
    return bool(ENVIRONMENT_NAME.search(name_parts(name)))


def secret_key_name(name):
    """True when the value under the key `name` of a report or of operation parameters is a secret."""
    name = str(name)
    return name != 'PWD' and bool(_REPORT_NAME.search(name_parts(name)))


def secret_query_name(name):
    """True when the value of the parameter `name` of a URL is a secret."""
    return secret_key_name(name) or name.lower() in _QUERY_ONLY or bool(re.search(rf'(?i){KEY_WORDS}', name))


def is_path(value):
    """True when `value` (possibly quoted) reads as a path or a reference to the shell: `/x`, `~`, `C:\\x`, `.`, `./x`, `$(pwd)`."""
    return bool(_PATH_VALUE.match(value))


def harmless_assignment(name, delimiter, text, position):
    """True for the two readings of `name <delimiter> value` (the value begins at `position` of `text`) that look like a secret and are none:
    an old working directory (`OLD_PWD=/path`), and code that assigns a call or an item to a name (`url_pat = re.compile(...)`: spaces around `=`,
    nothing quoted, the word ends with the closing bracket, or with the opening one of a dotted name when the call goes on in the next line)."""
    if name in WORKDIR_NAMES and _PATH_VALUE.match(text, position):
        return True
    if not _SPACED_EQUALS.search(delimiter) or not _CODE_START.match(text, position):
        return False
    word = _WORD.match(text, position).group(0)   # read once for each space before it: linear
    code = _CODE_START.match(word)
    if code is None:
        return False
    if code.end() == len(word):
        return '.' in word
    return word.endswith({'(': ')', '[': ']'}[code.group(1)])


# Quoted: the whole quoted text up to the first closing quote that no backslash escapes (an unterminated quote takes the rest of the line, also one
# that ends in a backslash); unquoted: a word up to a space, `,` or `;`. The quoted alternatives start every part with a different character or end
# the line, so the match is linear (no catastrophic backtracking).
VALUE_PATTERN = (r'(?:\x22(?:\\[^\r\n]|[^\x22\\\r\n])*(?:\x22|\\?(?=[\r\n]|$))|\x27(?:\\[^\r\n]|[^\x27\\\r\n])*(?:\x27|\\?(?=[\r\n]|$))'
                 r'|[^\s\x22\x27,;][^\s,;]*)')
# The short keys `pat` and `pwd`: the key and the delimiter (the value, `VALUE_PATTERN`, follows on the same line; a lone `{` or `[` opens a
# structure and is no value).
#   alone (`pat=`, `--pwd=`, `;Pwd=`): only before `=` or as a quoted key (`"pat":`), because `pwd: ...` and `PAT: ...` are ordinary prose;
#     `PWD` (upper case) before a path, `.` or `$(` / `${` is the working directory, `$PWD` a reference to it;
#   at the end of a longer name (`DB_PWD`, `azure-pat`, `githubPat`, `ADOPat`): also before `:`;
#   followed by more parts, in upper case (`GITHUB_PAT_RO`, `DB_PWD_PROD`) or after camelCase (`githubPat_ro`): also before `:`; not when a part
#     says that the value is a place (`_PATH`, `_DIR`, `_FILE`, `_HOME`, `_URL`). A further part with `pat` / `pwd` is matched at its own place
#     (which also keeps the search linear).
# The pattern begins with the letters of the key and looks behind them afterwards: the engine then jumps from `p` to `p` and a large document costs little.
_COMPOUND_END = r'[\x22\x27]?[ \t]*(?::|=(?!=))'
_PLACE = r'(?:PATH|DIR|FILE|HOME|URL)(?![A-Za-z0-9])'
_SHORT_KEY = re.compile(
    r'(?m)[Pp](?:[Aa][Tt]|[Ww][Dd])'
    r'(?:(?<=P(?:AT|WD))(?<![A-Za-z0-9]...)(?:_(?!(?:PAT|PWD)(?![A-Z0-9])|' + _PLACE + r')[A-Z0-9]+)+' + _COMPOUND_END +
    r'|(?:(?<=[a-z0-9]P(?:AT|WD|at|wd))|(?<=[A-Z]P(?:at|wd)))(?:_(?![A-Za-z0-9]*(?i:pat|pwd)(?![A-Za-z0-9])|(?i:' + _PLACE + r'))[A-Za-z0-9]+)*' + _COMPOUND_END +
    r'|(?<=[A-Za-z0-9][_-]...)' + _COMPOUND_END +
    r'|(?<![A-Za-z0-9_$]...)(?!(?<=PWD)[\x22\x27]?[ \t]*[=:][ \t]*[\x22\x27]?(?:[/~\\]|[A-Za-z]:[\\/]|\$[({]|\.(?:[\s/\x22\x27]|$)))'
    r'(?:[\x22\x27][ \t]*[=:]|[ \t]*=(?!=)))[ \t]*(?![{\[](?:[\x22\x27\s]|$))(?=[^\s,;])')
_VALUE = re.compile(VALUE_PATTERN)


def short_pairs(text):
    """`(start, value_start, end)` of every `pat` / `pwd` pair of `text` that hides a secret. Skipped: `harmless_assignment`, the flag
    `--pwd <path>`, and a "value" that is the next secret key (`githubPat: DB_PWD: x`). The text after the delimiter of a skipped one is
    searched again, so a secret inside it is still found. A skipped pair costs no walk through its value: the whole search stays linear."""
    position = 0
    while True:
        found = _SHORT_KEY.search(text, position)
        if found is None:
            return
        begin = found.end()
        position = begin
        start = found.start()
        while start and (text[start - 1].isalnum() or text[start - 1] in '_-'):
            start -= 1
        name = text[start:found.start() + 3]
        head = found.group(0)
        # the next key can only stand where a value is expected after `:` or after a space; `PWD=Word:` is a password that ends with a colon
        following = _NEXT_KEY.match(text, begin) if head.rstrip().endswith(':') or head != head.rstrip() else None
        if ((following and secret_key_name(following.group(1))) or harmless_assignment(name, head, text, begin)
                or (name == '--pwd' and _PATH_VALUE.match(text, begin))):
            continue
        value = _VALUE.match(text, begin)
        if value is None:
            continue
        position = value.end()
        yield found.start(), begin, value.end()


def short_pair_patterns():
    """Every pattern `short_pairs` reads, also through its helpers, for the pin of its rule in `mask_sieve` (a test derives the same set)."""
    return (_SHORT_KEY, _VALUE, _NEXT_KEY, _PATH_VALUE, _SPACED_EQUALS, _CODE_START, _WORD, _REPORT_NAME, _CAMEL_PART)


def has_short_pair(text, minimum):
    """True when `text` holds a `pat` / `pwd` pair whose value (without its quotes) has at least `minimum` characters."""
    return any(len(text[begin:end].strip('\x22\x27')) >= minimum for _start, begin, end in short_pairs(text))


# --- searches that stay linear on a very long word (the input of the scans comes from the network): a plain regex that begins with `*` before the
# literal it needs tries every start of the word and walks to its end from each of them. Here the literal (or the run of the name) is found
# first, once, and what stands before it is checked within that one run.

_SCHEME_CHAR = re.compile(r'(?i)[a-z0-9+.-]')
_LETTER = re.compile(r'(?i)[a-z]')
_LETTER_AT_BOUNDARY = re.compile(r'(?i)\b[a-z]')
_USERINFO = re.compile(r'://[^/\s]*@')              # up to the last `@` of the authority
_USER_PASSWORD = re.compile(r'://[^/\s:@]+:[^/\s@]+@')
_JWT_TAIL = re.compile(r'\.(?=[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5})')
_JWT_CHAR = re.compile(r'[A-Za-z0-9_-]')
_JWT_HEAD = re.compile(r'\beyJ')
_BOUNDARY = re.compile(r'\b')


def _run_start(text, end, character):
    """Where the run of characters of `character` that ends at `end` begins."""
    start = end
    while start and character.match(text, start - 1):
        start -= 1
    return start


def _after_scheme(text, found, letter):
    return letter.search(text, _run_start(text, found.start(), _SCHEME_CHAR), found.start()) is not None


def mask_url_userinfo(text, mask='***'):
    """`scheme://user:secret@host` -> `scheme://***@host`."""
    pieces, done = [], 0
    for found in _USERINFO.finditer(text):
        if _after_scheme(text, found, _LETTER_AT_BOUNDARY):
            pieces += [text[done:found.start() + 3], mask]
            done = found.end() - 1
    return ''.join(pieces) + text[done:] if pieces else text


def has_url_password(text):
    """True when `text` holds `scheme://user:password@`."""
    return any(_after_scheme(text, found, _LETTER) for found in _USER_PASSWORD.finditer(text))


_PRIVATE_KEY = re.compile(r'-----BEGIN ([A-Z ]*)(?=-----)')


def has_private_key(text):
    """True when `text` holds `-----BEGIN ... PRIVATE KEY...-----`."""
    return any('PRIVATE KEY' in found.group(1) for found in _PRIVATE_KEY.finditer(text))


PRIVATE_KEY_WINDOW = 65536   # a private key block is masked up to its END line, or at most this far from its header (a block that is cut off)


# The stages of the masking (CORE-2120-RMASK). The text of `common._mask_text` goes through named stages one after another. A `trace` is None (nothing
# is recorded and the patterns run as plain `sub`) or a list that receives `(name, input, spans)` for every stage, in the order of the stages, also for
# one that did not run (empty `spans`). `spans` are the `(start, end)` of what the stage replaced, sorted and disjoint, in the coordinates of its own
# `input`; outside them the input of the next stage is the same text.

def traced(trace, name, text):
    """The list that receives the spans of the stage `name`, whose input is `text`; None when nothing is recorded."""
    if trace is None:
        return None
    spans = []
    trace.append((name, text, spans))
    return spans


def substituted(pattern, replacement, text, spans):
    """`pattern.sub(replacement, text)`; a list `spans` also receives the span of every match, in the coordinates of `text`."""
    if spans is None:
        return pattern.sub(replacement, text)

    def replace(found):
        spans.append(found.span())
        return replacement(found) if callable(replacement) else found.expand(replacement)
    return pattern.sub(replace, text)


def mask_private_key_blocks(text, mask='[REDACTED]', spans=None):
    """`text` with every block `-----BEGIN ... PRIVATE KEY...-----` up to the closing `-----END ...-----` masked as a whole. A block without an END
    line within `PRIVATE_KEY_WINDOW` characters of its header is masked up to that limit (or to the end of the text). A block ends at the latest
    where the header of the next private key block starts: a block cut off before its END line (or before the dashes that close it) must not swallow
    that header, and the next block is masked from its own header. Any other `-----BEGIN` (a certificate, a bare one in a comment, a broken header)
    cuts nothing (CORE-2111-PEM). Linear: one pass over the headers, a fixed number of `find` per header over parts that do not overlap.
    A list `spans` receives the `(start, end)` of every block."""
    if '-----BEGIN' not in text:
        return text
    heads = [found for found in _PRIVATE_KEY.finditer(text) if 'PRIVATE KEY' in found.group(1)]
    pieces, done = [], 0
    for index, found in enumerate(heads):
        following = heads[index + 1].start() if index + 1 < len(heads) else len(text)
        limit = min(following, found.start() + PRIVATE_KEY_WINDOW)
        end_line = text.find('-----END', found.end(), limit)
        end = limit
        if end_line >= 0:
            closing = text.find('-----', end_line + 8, limit)
            end = closing + 5 if closing >= 0 else limit
        pieces += [text[done:found.start()], mask]
        if spans is not None:
            spans.append((found.start(), end))
        done = end
    return ''.join(pieces) + text[done:] if pieces else text


# The shapes of tokens that carry no name: `(literals, pattern)`. A pattern runs only when the text holds one of its literals (a sieve, much cheaper
# than the search; the literals are looked for in the text as it is, the patterns have no `(?i)`). A boundary is a fixed-width lookbehind at the start
# of the pattern, so that a prefix inside a longer run (`xghp_...`, `ghp_ghp_...`) is neither a start nor a quadratic retry. Minimum lengths follow
# the measurement of MASK-5 (no false hit on the docs and the runs of all repositories); the bare `sk-` takes alphanumerics only (a language code
# such as `sk-SK-ViktoriaNeural` is not a token).
# A token may follow an escape of serialized text (`\\n`, `\\u0027`, `%20`), whose last character is a letter or a digit: the plain boundary
# would not let it start there. Every branch of a lookbehind has a fixed width. A terminal colour sequence (CSI) has no fixed width: see `mask_token_shapes`.
_ESCAPES = r'(?<=\\[nrtfvae])|(?<=\\[0-7]{3})|(?<=\\x[0-9A-Fa-f]{2})|(?<=\\u[0-9A-Fa-f]{4})|(?<=%[0-9A-Fa-f]{2})'
_LEFT = r'(?:(?<![A-Za-z0-9])|' + _ESCAPES + ')'
TOKEN_SHAPES = (
    # MASK-GAPS: the second branch of the first three takes the same prefix glued to a letter or a digit before it (`x3ghp_...`), where a real token is
    # longer than the minimum above (36 characters of GitHub, 82 of the fine-grained one, 20 of GitLab; the thresholds 30 / 40 are a margin below the first two, the 20 of GitLab is the length itself):
    # a short body glued to a word stays plain text (the measurement of MASK-5). The body has no `_` for GitHub (`ghp_ghp_...` is no quadratic retry) and one
    # branch makes one pass over the text, not two.
    (('ghp_', 'gho_', 'ghu_', 'ghs_', 'ghr_'), re.compile(_LEFT + r'gh[pousr]_[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{30,}')),
    (('github_pat_',), re.compile(_LEFT + r'github_pat_[A-Za-z0-9_-]{8,}|github_pat_[A-Za-z0-9_]{40,}')),
    (('glpat-',), re.compile(_LEFT + r'glpat-[A-Za-z0-9_-]{8,}|glpat-[A-Za-z0-9_-]{20,}')),
    (('xoxa-', 'xoxb-', 'xoxp-', 'xoxr-', 'xoxs-'), re.compile(_LEFT + r'xox[abprs]-[A-Za-z0-9_-]{8,}')),
    (('sk-ant-', 'sk-proj-', 'sk-svcacct-'), re.compile(_LEFT + r'sk-(?:ant|proj|svcacct)-[A-Za-z0-9_-]{8,}')),
    (('sk-',), re.compile(_LEFT + r'sk-[A-Za-z0-9]{20,}')),
    (('k_live_', 'k_test_'), re.compile(_LEFT + r'[spr]k_(?:live|test)_[A-Za-z0-9]{8,}')),
    (('AKIA', 'ASIA'), re.compile(r'(?:AKIA|ASIA)[0-9A-Z]{16}')),
    (('AIza',), re.compile(_LEFT + r'AIza[0-9A-Za-z_-]{30,}')),
    (('npm_',), re.compile(_LEFT + r'npm_[A-Za-z0-9]{30,}')),
    (('eyJ',), re.compile(r'(?:(?<![A-Za-z0-9_-])|' + _ESCAPES + r')eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{5,}')),
    (('hooks.slack.com/services/',), re.compile(r'hooks\.slack\.com/services/[A-Z0-9]+/[A-Z0-9]+/[A-Za-z0-9]+')),
)


# What the scan of the outgoing feedback (`feedback.py`) always found without a left boundary and with its own minimum lengths (20 / 15): a prefix inside a longer run
# (`xghp_...`) is still a finding there. `has_token_shape(text, loose=True)` adds these to the shapes above, so the scan loses no hit it had.
LOOSE_SHAPES = (
    (('ghp_', 'gho_', 'ghu_', 'ghs_', 'ghr_'), re.compile(r'gh[pousr]_[A-Za-z0-9]{20,}')),
    (('github_pat_',), re.compile(r'github_pat_[A-Za-z0-9_]{20,}')),
    (('glpat-',), re.compile(r'glpat-[A-Za-z0-9_-]{15,}')),
)

# The prefixes of tokens that the scan of the retro records takes whole (`retro.py`: a run of word characters behind the prefix, whatever its length).
TOKEN_PREFIX_PATTERN = r'sk-(?:ant|proj|svcacct)-|gh[pousr]_|github_pat_|glpat-|xox[abprs]-'


def has_token_shape(text, loose=False):
    """True when `text` holds a token of a shape of `TOKEN_SHAPES` (a sieve of literals first); `loose` also takes the shapes of `LOOSE_SHAPES`.
    The scans of `feedback`, `prototype` and the mask of `common.redact` read one list of shapes."""
    shapes = TOKEN_SHAPES + LOOSE_SHAPES if loose else TOKEN_SHAPES
    return any(any(literal in text for literal in literals) and pattern.search(text) is not None for literals, pattern in shapes)


_CSI = re.compile(r'(?:\x1b|\\(?:x1[bB]|u001[bB]|033|e))\[[0-9;:<=>?]*[ -/]*[@-~]')   # a terminal control sequence, also as it stands in serialized text
_CSI_MARKS = ('\x1b[', '\\x1b[', '\\x1B[', '\\u001b[', '\\u001B[', '\\033[', '\\e[')
_SEPARATOR_RANGES = (range(0xE000, 0xF900), range(0xF0000, 0xFFFFE))   # private use characters


def _mask_shapes(text, mask, trace=None, round_name=''):
    """One round of the stages of the token shapes (`shape:<first literal>`, `TOKEN_SHAPES` is their catalogue) and of the private key blocks (`pem`).
    A further step here must be in `shape_stages` too: the window sieve (`mask_sieve`) runs that list, not this function."""
    for literals, pattern in TOKEN_SHAPES:
        spans = None if trace is None else traced(trace, round_name + 'shape:' + literals[0], text)
        if any(literal in text for literal in literals):
            text = substituted(pattern, mask, text, spans)
    return mask_private_key_blocks(text, mask, None if trace is None else traced(trace, round_name + 'pem', text))


def shape_stages(mask='[REDACTED]'):
    """The stages of one round of `_mask_shapes` as `(name, run, sources)` for the window sieve (`mask_sieve`): `run(text, spans)` masks `text`;
    `sources` are what the stage reads. The last one, `pem`, is for the whole text only."""
    shapes = [('shape:' + literals[0], lambda text, spans, pattern=pattern: substituted(pattern, mask, text, spans), (literals, pattern))
              for literals, pattern in TOKEN_SHAPES]
    return [*shapes, ('pem', lambda text, spans: mask_private_key_blocks(text, mask, spans), (_PRIVATE_KEY,))]


def _skipped_round(text, trace):
    """The stages of the second round, recorded as not run."""
    names = ['separate', *('shape:' + literals[0] for literals, _pattern in TOKEN_SHAPES), 'pem', 'join']
    trace.extend(('csi:' + name, text, []) for name in names)


def mask_token_shapes(text, mask='[REDACTED]', trace=None):
    """`text` with every token of a known shape (`TOKEN_SHAPES`) and every private key block masked, whatever name stands before it.

    A colour sequence (`ESC[01;31m`, `ESC[38;5;208m`, `ESC[K`) ends in a letter, so a token right behind it would fail the left boundary, and the
    sequence has no fixed width for a lookbehind. The plain masking runs first (it also catches a token that a sequence of its own letters would
    swallow, `ESC[` + `ghp_...`). Then, in a text that holds a sequence, a character that is no part of the text is put behind each sequence for a
    second masking and taken out again afterwards. Not covered: `ESC(B`, the sequences of other kinds than CSI, the one-byte CSI (`\\x9b`), a sequence without its final letter,
    and a text that holds every private use character (the second pass is skipped, only the plain one runs).

    A `trace` (see `traced`) receives the stages of the first round, then `csi:separate` (empty spans: the places where the separator is put in),
    the stages of the second round (`csi:shape:...`, `csi:pem`) and `csi:join` (the separators that are taken out). THE COORDINATES OF THE STAGES OF
    THE SECOND ROUND AND OF `csi:join` ARE THOSE OF THE TEXT WITH THE SEPARATORS IN IT, which is longer than the text before and after the round."""
    text = _mask_shapes(text, mask, trace)
    separator = None
    if any(mark in text for mark in _CSI_MARKS):
        used = set(text)
        separator = next((char for chars in _SEPARATOR_RANGES for char in map(chr, chars) if char not in used), None)
    if separator is None:
        if trace is not None:
            _skipped_round(text, trace)
        return text
    places = traced(trace, 'csi:separate', text)

    def separate(found):
        if places is not None:
            places.append((found.end(), found.end()))
        return found.group() + separator
    masked = _mask_shapes(_CSI.sub(separate, text), mask, trace, 'csi:')
    spans = traced(trace, 'csi:join', masked)
    if spans is not None:
        spans.extend((at, at + 1) for at, char in enumerate(masked) if char == separator)
    return masked.replace(separator, '')


def has_jwt(text):
    """True when `text` holds a token of the shape `eyJ<10+>.<10+>.<5+>` that begins at a word boundary."""
    return any(_JWT_HEAD.search(text, _run_start(text, found.start(), _JWT_CHAR), max(0, found.start() - 10)) is not None
               for found in _JWT_TAIL.finditer(text))


def named_values(text, run, word, tail, limit=None):
    """`(name_start, tail_match)` for every run of `run` (the characters of a name) that holds `word` and is followed by `tail` (matched at the end
    of the run). `limit`: at most that many characters of the name before the word (counted from a word boundary) and after it."""
    for name in run.finditer(text):
        start, end = name.span()
        followed = tail.match(text, end)
        if followed is None:
            continue
        if limit is None:
            if word.search(text, start, end):
                yield start, followed
            continue
        position = max(start, end - limit - 40)   # a word further from the end cannot have `limit` characters or fewer after it
        while True:
            found = word.search(text, position, end)
            if found is None:
                break
            position = found.start() + 1
            if end - found.end() > limit:
                continue
            boundary = _BOUNDARY.search(text, max(start, found.start() - limit))
            if boundary is not None and boundary.start() <= found.start():
                yield boundary.start(), followed
                break
