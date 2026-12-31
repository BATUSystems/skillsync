"""Detection of the prototype gate lines in the header of a plan (CORE-2130 A2, D8).

`quality.readiness` asks `plan_has_gate_lines` whether the gate is needed at all, without loading `prototype`, which imports
these names and reads the lines themselves.
"""
import re

from .common import file_lines

# Near misses (typos, bullets, bold, a space before the colon) are refused instead of being ignored (fail closed).
_NEAR_PROTOTYPE = re.compile(r'(?i)^[ \t]*(?:(?:[-*+>]|[0-9]+[.)])[ \t]*)*[*_]{0,2}prototype?[*_]{0,2}[ \t]*:')
_NEAR_BYPASS = re.compile(r'(?i)^\W*(?:bramka\s+prototypu|prototype\s+gate)')


def _plan_header(text):
    """The plan header: the text before the first line starting with `## `."""
    lines = []
    for line in file_lines(text):   # a rare separator inside a line (VT, FF, NEL, LS, ...) must not cut a `Prototyp:` path to a shorter, valid one
        if line.startswith('## '):
            break
        lines.append(line)
    return lines


def _gate_line_kind(line):
    """`'prototype'`, `'bypass'` or None: a header line that is, or nearly is, a gate line."""
    if line.lstrip().startswith('#'):
        return None
    if _NEAR_PROTOTYPE.match(line):
        return 'prototype'
    if _NEAR_BYPASS.match(line):
        return 'bypass'
    return None


def plan_has_gate_lines(text):
    """True when the plan header has a `Prototyp:` or a `Bramka prototypu:` line, also a malformed one."""
    return any(_gate_line_kind(line) for line in _plan_header(text))
