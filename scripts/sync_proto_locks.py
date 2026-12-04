#!/usr/bin/env python3
"""Refresh the generated lock block of `skillsync_workflow/prototype_server.py` from `skillsync_workflow/locks.py`.

The prototype server is a standalone module (copied alone to other hosts): inside the package it takes the locks from `locks`
(`if __package__:`), and a copy without the package runs the `else:` branch, which holds the code of `locks.py` between
`# BEGIN SHARED prototype-server` and `# END SHARED prototype-server`, indented, between `# BEGIN GENERATED proto-locks` and
`# END GENERATED proto-locks`. Edit `locks.py` and run this script; never edit the block by hand. Every import of `locks.py`
must be an import of the server before the block (exit 2 otherwise: the copy would fail with a NameError at run time).
`--check` only compares (exit 1 when the block is stale), as the test `test_skillsync_proto_locks` does.
"""
import argparse
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / 'skillsync_workflow' / 'locks.py'
SERVER = ROOT / 'skillsync_workflow' / 'prototype_server.py'
SHARED_BEGIN = '# BEGIN SHARED prototype-server'
SHARED_END = '# END SHARED prototype-server'
BEGIN = '    # BEGIN GENERATED proto-locks'
END = '    # END GENERATED proto-locks'
HEADER = ('    # Generated from skillsync_workflow/locks.py by scripts/sync_proto_locks.py.\n'
          '    # Edit locks.py and run the script; do not change this block by hand (a test compares the two).\n')


def _between(lines, begin, end, name):
    """`(first, last)` indexes of the marker lines; exactly one of each, in order."""
    starts = [i for i, line in enumerate(lines) if line == begin]
    ends = [i for i, line in enumerate(lines) if line == end]
    if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
        raise ValueError('%s: expected one "%s" followed by one "%s"' % (name, begin.strip(), end.strip()))
    return starts[0], ends[0]


def block(source):
    """The text of the server block (markers included), ending with a newline."""
    lines = source.split('\n')
    first, last = _between(lines, SHARED_BEGIN, SHARED_END, 'locks.py')
    body = ''.join(('    ' + line if line else '') + '\n' for line in lines[first + 1:last])
    return BEGIN + '\n' + HEADER + body + END + '\n'


def _imported(source, before=None):
    """Names bound by the module-level imports (also inside a top-level `try`/`if`), optionally only those above line `before`."""
    names = set()
    pending = list(ast.parse(source).body)
    while pending:
        node = pending.pop()
        if before is not None and node.lineno >= before:
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom) and node.module == '__future__':
                continue
            names.update(alias.asname or alias.name.split('.')[0] for alias in node.names)
        elif isinstance(node, ast.Try):
            pending.extend(node.body + [item for handler in node.handlers for item in handler.body] + node.orelse + node.finalbody)
        elif isinstance(node, ast.If):
            pending.extend(node.body + node.orelse)
    return names


def missing_imports(source, server):
    """Imports of `locks.py` that the server does not have above its block (sorted)."""
    first, _last = _between(server.split('\n'), BEGIN, END, 'prototype_server.py')
    return sorted(_imported(source) - _imported(server, before=first + 1))


def replaced(server, wanted):
    lines = server.split('\n')
    first, last = _between(lines, BEGIN, END, 'prototype_server.py')
    return '\n'.join(lines[:first] + wanted.rstrip('\n').split('\n') + lines[last + 1:])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--check', action='store_true', help='exit 1 when the block of the server is stale')
    args = parser.parse_args(argv)
    try:
        source = SOURCE.read_text(encoding='utf-8')
        server = SERVER.read_text(encoding='utf-8')
        updated = replaced(server, block(source))
        missing = missing_imports(source, updated)   # the server as it will be: an empty block is not valid Python
    except (ValueError, SyntaxError) as error:
        print(error, file=sys.stderr)
        return 2
    if missing:
        print('prototype_server.py: the lock block needs imports the server does not have: ' + ', '.join(missing), file=sys.stderr)
        return 2
    if updated == server:
        return 0
    if args.check:
        print('prototype_server.py: the generated lock block is stale; run scripts/sync_proto_locks.py', file=sys.stderr)
        return 1
    SERVER.write_text(updated, encoding='utf-8', newline='\n')
    print('prototype_server.py: lock block updated')
    return 0


if __name__ == '__main__':
    sys.exit(main())
