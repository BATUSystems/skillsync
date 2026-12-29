"""The optional native line sieve of the leak scanner and of the masking of secrets (`mask_sieve`).

`skillsync_native.sieve(text, spec)` returns the 0-based numbers of the lines (as `str.splitlines()` numbers them) that MAY hold a match: a line
passes when it contains one of the literals (ASCII, case-insensitive). The sieve is an optimisation and never decides: `re` still decides on
every line that passes, so a literal must be a substring of EVERY match of the rule it stands for (the caller proves it). This module adds the
two things the native side leaves to Python: every line with a non-ASCII character passes (so no folding of Unicode letters can slip a hit
through the sieve), and the answer of the native module is validated before it is trusted. A caller may turn the first one off
(`LineSieve.candidates(..., non_ascii=False)`); the folding of Unicode letters is then its own duty. The answer is validated either way.

`SKILLSYNC_NATIVE`: not set or empty (auto): the sieve is used when the module is installed and fits, and any failure falls back silently to the
full scan (the same result). `0`: never used. `1`: the module is required: a missing module, a wrong `ABI_VERSION`, an exception of `sieve()`
an answer that fails the validation or a wrong answer to the known probe text is a `SieveError` (the scanner reports it as BLOCKED; the masking counts it and
finds the lines in Python), never a silent fall back. Any other value is a
`SieveError` too. `1` binds a sieve that is built: a scan that cannot be sieved at all (a pattern of a project or of a target has no
`prefilter`, so there are no literals) runs in full whatever the value, and a scan of commits only never builds one. The module is imported only
here, lazily, in `_load`; it imports nothing of the package (kernel module).
"""
import os

ENV = 'SKILLSYNC_NATIVE'
ABI_VERSION = 1
_RETHROWN = (KeyboardInterrupt, SystemExit, GeneratorExit)
_SEPARATORS = '\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029'
# A known question asked of every module before it is trusted: an answer of the right shape but the wrong meaning (an old prototype wheel, a
# foreign module of that name, `[]` for everything) would hide findings silently. Every kind of line break, an empty line, a capital letter.
_PROBE_LITERALS = ('b',)
_PROBE_TEXT = 'a\r\nB\n\u2028b\x85x\x0bB\x1cq\x0cab\rc\u2029b'
_PROBE_ANSWER = [n for n, line in enumerate(_PROBE_TEXT.splitlines()) if 'b' in line.lower()]


class SieveError(ValueError):
    """The native sieve cannot be used as `SKILLSYNC_NATIVE` demands. The message is one fixed line and never holds the scanned text."""


def mode(environ=None):
    """`'auto'` (empty or not set), `'off'` (`0`) or `'on'` (`1`, required); `SieveError` for any other value."""
    value = (os.environ if environ is None else environ).get(ENV, '')
    if value == '':
        return 'auto'
    if value == '0':
        return 'off'
    if value == '1':
        return 'on'
    raise SieveError(f'{ENV} must be empty, 0 or 1')


def check_literals(literals, empty=False):
    """The literals as a tuple, or `ValueError`: each one a non-empty lowercase ASCII text with no line separator; the list is not empty
    unless `empty`."""
    if not isinstance(literals, (list, tuple)) or (not literals and not empty):
        raise ValueError('a prefilter must be a non-empty list of literals')
    for literal in literals:
        if (not isinstance(literal, str) or not literal or not literal.isascii() or literal != literal.lower()
                or any(char in literal for char in _SEPARATORS)):
            raise ValueError('a prefilter literal must be a non-empty lowercase ASCII text without line separators')
    return tuple(literals)


def _load():
    """The native module, or None when it is not installed. The only import of `skillsync_native` in the product."""
    try:
        import skillsync_native
    except ImportError:
        return None
    return skillsync_native


class LineSieve:
    """A compiled sieve for one set of literals."""

    def __init__(self, native, spec, strict):
        self._native, self._spec, self._strict = native, spec, strict

    @classmethod
    def create(cls, literals, environ=None):
        """The sieve for `literals` (lowercase ASCII literals), or None when the sieve is not used: `SKILLSYNC_NATIVE=0`, `literals` is None (some
        rule cannot be sieved), or (auto) the native module is missing or does not fit. With `SKILLSYNC_NATIVE=1` a module that is missing or does
        not fit is a `SieveError`."""
        chosen = mode(environ)
        if chosen == 'off' or literals is None:
            return None
        strict = chosen == 'on'
        try:
            native = _load()
        except BaseException as error:   # a broken wheel can fail in more ways than a missing one
            if isinstance(error, _RETHROWN):
                raise
            if not strict:
                return None
            raise SieveError(f'{ENV}=1 but the module skillsync_native cannot be imported ({type(error).__name__})') from None
        if native is None:
            if strict:
                raise SieveError(f'{ENV}=1 but the module skillsync_native is not installed')
            return None
        try:
            if getattr(native, 'ABI_VERSION', None) != ABI_VERSION:
                raise SieveError(f'{ENV}=1 but skillsync_native has another ABI version than this generator ({ABI_VERSION})')
            spec = native.Sieve(sorted(set(check_literals(list(literals), empty=True))))
            if native.sieve(_PROBE_TEXT, native.Sieve(list(_PROBE_LITERALS))) != _PROBE_ANSWER:
                raise SieveError(f'{ENV}=1 but skillsync_native gives a wrong answer to a known text')
        except BaseException as error:
            if isinstance(error, _RETHROWN):
                raise
            if not strict:
                return None
            if isinstance(error, SieveError):
                raise
            raise SieveError(f'{ENV}=1 but the native sieve could not be built ({type(error).__name__})') from None
        return cls(native, spec, strict)

    def _failed(self, message):
        """A strict sieve (`SKILLSYNC_NATIVE=1`) turns a failure into a `SieveError`; an automatic one is switched off and the scan goes on in full."""
        if self._strict:
            raise SieveError(f'{ENV}=1 but {message}')
        self._native = None
        return None

    def candidates(self, text, lines, *, non_ascii=True):
        """The sorted numbers of the lines of `text` (= `lines`, `text.splitlines()`) that must be scanned, or None for "scan every line"
        (a text the native side cannot take, as one with a lone surrogate).

        `non_ascii=True`: every line with a non-ASCII character is among them. `non_ascii=False`: only the lines the native side found, which
        folds the case of ASCII letters alone. The caller then answers for the letters outside ASCII: before it trusts the answer it must rule
        out every text with a letter that `re` with `(?i)` takes for an ASCII letter (U+0130, U+0131, U+017F, the Kelvin sign U+212A)."""
        if not lines:
            return []
        if self._native is None:
            return None
        if not text.isascii():
            try:
                text.encode('utf-8')
            except UnicodeEncodeError:
                return None   # a lone surrogate: the data, not the module; the full scan decides
        failure = None
        try:
            found = self._native.sieve(text, self._spec)
        except BaseException as error:
            if isinstance(error, _RETHROWN):
                raise
            failure = type(error).__name__
        if failure is not None:   # outside the handler: the error carries no chain that could hold the scanned text
            return self._failed(f'the native sieve failed ({failure})')
        count, previous = len(lines), -1
        if not isinstance(found, list):
            return self._failed('the native sieve returned an invalid answer')
        for number in found:
            if type(number) is not int or not previous < number < count:
                return self._failed('the native sieve returned an invalid answer')
            previous = number
        if non_ascii is False or text.isascii():   # nothing but a plain False turns the lines outside ASCII off
            return found
        extra = [number for number, line in enumerate(lines) if not line.isascii()]
        return sorted(set(found).union(extra)) if extra else found
