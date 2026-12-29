"""FROZEN copy of the behaviour of the leak scanner and of the masking from before CORE-2700-PERFPY (steps P3 and P4).

The reference of `test_skillsync_leakguard_differential.py` and `test_skillsync_redact_differential.py`. Do NOT update it together with the
product code: a speed-up must give the same results as this copy. Change it only when the behaviour itself changes on purpose.

Only what P3 and P4 may touch is copied; the pieces outside their scope (identity matcher, path classes, `short_pairs`, the HTML helpers) are
the product ones, so both sides share them.
"""
import fnmatch
import html
import re
import unicodedata
from pathlib import PurePosixPath

from skillsync_workflow import common, secret_words
from skillsync_workflow.security import leakguard

# --------------------------------------------------------------------------- scanner (leakguard._Scanner)

_TRAILER = re.compile(r'^Co-Authored-By:\s*[^<>]*<([^<>\s]+)>\s*$', re.IGNORECASE)


def _path_matches(rel, globs):
    name = PurePosixPath(rel).name
    return any(fnmatch.fnmatchcase(rel, glob) or ('/' not in glob and fnmatch.fnmatchcase(name, glob))
               for glob in globs)


def rule_applies(rule, surface, cls, rel):
    if surface not in rule.applies_to or cls not in rule.path_classes:
        return False
    return not rule.paths or _path_matches(rel, rule.paths)


def _class_preserving_filler(text):
    out = []
    for char in text:
        if char.isdigit():
            out.append('7' if char != '7' else '3')
        elif char.isalpha() and char.isupper():
            out.append('Q' if char != 'Q' else 'Z')
        elif char.isalpha():
            out.append('q' if char != 'q' else 'z')
        else:
            out.append(char)
    return ''.join(out)


class FrozenScanner:
    """`leakguard._Scanner` as it was. `selected` and `spans` are its two inline expressions named, so that a test can weaken one of them."""

    def __init__(self, patterns, matcher, target, target_kind, trailer_allow):
        self.patterns = patterns
        self.matcher = matcher
        self.target = target
        self.target_kind = target_kind
        self.trailer_allow = {address.lower() for address in trailer_allow}
        self.findings = set()
        self.skip_categories = frozenset()

    def selected(self, surface, cls, rel, header_email):
        return [rule for rule in self.patterns.patterns
                if not (rule.category in self.skip_categories or (header_email and rule.category == 'email'))
                and rule_applies(rule, surface, cls, rel)]

    def spans(self, rule, text):
        return [(m.start(), m.end()) for m in rule.compiled.finditer(text) if m.end() > m.start()]

    def identity_hits(self, text, cls, exempt):
        return [(start, end, 'identity-' + term.kind, True) for start, end, term in self.matcher.find(text)
                if not leakguard.term_allowed(term, self.target, self.target_kind, cls)]

    def line(self, text, surface, cls, rel, path, location, exempt=False, header_email=False):
        hits = []
        if not exempt:
            for rule in self.selected(surface, cls, rel, header_email):
                hits.extend((start, end, rule.category) for start, end in self.spans(rule, text))
        hits.extend(self.identity_hits(text, cls, exempt))
        if not hits:
            return
        sources = [lambda value, rule=rule: [m.span() for m in rule.compiled.finditer(value)]
                   for rule in self.patterns.allow if rule_applies(rule, surface, cls, rel)]
        if surface == 'commit' and self.trailer_allow:
            sources.append(self._trailer_spans)
        allowed = [(source, source(text)) for source in sources]
        for start, end, category, *identity in hits:
            if self._suppressed(text, start, end, bool(identity), allowed):
                continue
            column = f'{location}:{start + 1}' if location else str(start + 1)
            self.findings.add((path, category, column))

    def _trailer_spans(self, value):
        match = _TRAILER.match(value)
        return [match.span(1)] if match and match.group(1).lower() in self.trailer_allow else []

    @staticmethod
    def _suppressed(text, start, end, identity, allowed):
        filled = None
        for source, spans in allowed:
            if not any(a <= start and end <= b for a, b in spans):
                continue
            if not identity:
                return True
            if filled is None:
                filled = text[:start] + _class_preserving_filler(text[start:end]) + text[end:]
            if not any(a <= start and end <= b for a, b in source(filled)):
                return True
        return False

    def text(self, content, rel, path, prefix, exempt):
        cls = leakguard.path_class(rel)
        for number, line in enumerate(content.splitlines(), 1):
            self.line(line, 'content', cls, rel, path, f'{prefix}{number}', exempt)

    def filename(self, rel, path, prefix=''):
        self.line(rel, 'filename', leakguard.path_class(rel, 'filename'), rel, path, f'{prefix}filename')

    def commit(self, sha, fields, message, label, kind='commit'):
        path = f'@{kind}:{sha[:12]}'
        for name, value, header_email in fields:
            self.line(value, 'commit', 'atrybucje', path, path, name, header_email=header_email)
        for number, line in enumerate(message.splitlines(), 1):
            self.line(line, 'commit', 'atrybucje', path, path, f'{label}:{number}')


# --------------------------------------------------------------------------- masking (common._mask_text, common._redact)

# deliberate changes since the freeze: MASK-CASE (the scheme in any case) and MASK-5 (the shapes of tokens, in `mask_text`)
URL_CREDENTIALS = re.compile(r'(?i)(https?://)[^/@\s][^/@\s:]*:[^/@\s]+@')
# MASK-GAPS: changed on purpose together with the product (a quoted value, the parameters of `Digest`)
# MASK-TESTENV: changed on purpose together with the product (a `Digest` value in single quotes, an unclosed quote)
AUTHORIZATION = re.compile(r'(?i)(authorization(?:\\*[\x22\x27])?\s*[:=]\s*(?:\\*[\x22\x27])?(?:(?:bearer|basic|digest)\s+)?)[^\s\x22\x27,;]+')
AUTHORIZATION_DIGEST = re.compile(r'(?i)(authorization(?:\\*[\x22\x27])?\s*[:=]\s*(?:\\*[\x22\x27])?digest\s+)(?:[\w-]+\s*=\s*(?:\\*\x22[^\x22\r\n]*\x22|\\*\x27[^\x27\r\n]*\x27|\\*[\x22\x27][^\s,;\x22\x27]*|[^\s,;\x22\x27]*)(?:\s*,\s*)?)+')
BEARER = re.compile(r'(?i)(\bbearer\s+)[^\s\x22\x27,;]+')
_VALUE_PATTERN = (r'(?:\x22(?:\\[^\r\n]|[^\x22\\\r\n])*(?:\x22|\\?(?=[\r\n]|$))|\x27(?:\\[^\r\n]|[^\x27\\\r\n])*(?:\x27|\\?(?=[\r\n]|$))'
                  r'|[^\s\x22\x27,;][^\s,;]*)')
SECRET_KEY_VALUE = re.compile(
    r'(?im)((?:password|passwd|token|secret|api[-_]?key|secret[-_]?key|access[-_]?key|private[-_]?key)[\x22\x27]?\s*[=:]\s*)' + _VALUE_PATTERN)
_FORMAT_HINT = re.compile('[­؀-؅؜۝܏࢐࢑࣢᠎​-‏‪-‮⁠-⁯﻿￹-￻'
                          '\U000110bd\U000110cd\U00013430-\U0001343f\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0001\U000e0020-\U000e007f]')
_HTML_PART = re.compile(r'(<[^<>]*>)')
_HTML_BLOCKS = re.compile(r'(</?(?:p|br|li|ul|ol|div|table|thead|tbody|tr|th|td|blockquote|pre|hr|h[1-6])\b[^<>]*>)')
_HTML_ID = re.compile(r' id="[^"]*"')


def masked_pair(head, value):
    quote = value[0] if value[:1] in ('"', "'") else ''
    escapes = len(value) - len(value[:-1].rstrip('\\')) - 1 if quote and len(value) > 1 else 0
    closed = bool(quote) and len(value) > 1 and value.endswith(quote) and escapes % 2 == 0
    return f'{head}{quote}[REDACTED]{quote if closed else ""}'


def mask_value(match):
    return masked_pair(match.group(1), match.group(0)[len(match.group(1)):])


def mask_short_pairs(text):
    pieces, done = [], 0
    for start, begin, end in secret_words.short_pairs(text):
        pieces += [text[done:start], masked_pair(text[start:begin], text[begin:end])]
        done = end
    return ''.join(pieces) + text[done:] if pieces else text


def mask_text(text, secrets):
    for secret in secrets:
        text = text.replace(secret, '[REDACTED]')
    text = URL_CREDENTIALS.sub(r'\1[REDACTED]@', text)
    for _literals, pattern in secret_words.TOKEN_SHAPES:   # MASK-5: the shapes of tokens, without their sieves
        text = pattern.sub('[REDACTED]', text)
    text = secret_words.mask_private_key_blocks(text)
    text = AUTHORIZATION_DIGEST.sub(r'\1[REDACTED]', text)
    text = AUTHORIZATION.sub(r'\1[REDACTED]', text)
    text = BEARER.sub(r'\1[REDACTED]', text)
    return mask_short_pairs(SECRET_KEY_VALUE.sub(mask_value, text))


def redact(value, secrets):
    """`common._redact` as it was, over the frozen `mask_text`."""
    if isinstance(value, dict):
        return {redact(key, secrets): _redact_html(item, secrets) if common.is_html_field(key, item) else redact(item, secrets)
                for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item, secrets) for item in value]
    if isinstance(value, tuple):
        return tuple(redact(item, secrets) for item in value)
    if not isinstance(value, str):
        return value
    if not value.isascii() and _FORMAT_HINT.search(value):
        plain = ''.join(char for char in value if unicodedata.category(char) != 'Cf')
        if plain != value:
            masked = mask_text(plain, secrets)
            if masked != plain:
                return masked
    return mask_text(value, secrets)


def _redact_html(rendered, secrets):
    blocks = _HTML_BLOCKS.split(common.map_html(rendered, lambda text: redact(text, secrets)))
    for index in range(0, len(blocks), 2):
        visible = html.unescape(_HTML_PART.sub('', blocks[index]))
        shown = redact(visible, secrets)
        if shown != visible:
            blocks[index] = html.escape(shown, quote=False)
            if index:
                blocks[index - 1] = _HTML_ID.sub('', blocks[index - 1])
    return ''.join(blocks)
